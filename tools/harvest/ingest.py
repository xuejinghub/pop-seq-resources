import json
import os
import re
from html.parser import HTMLParser
from urllib.parse import quote, urlsplit, urljoin
import urllib.request
from urllib.error import HTTPError

from .extract import (
    ACCESSION,
    clean,
    xml,
    text,
    open_license,
    observation,
    parse_jats,
    supplement_names,
    spreadsheet,
    permitted_zip,
)
from .net import address, trusted
from .sources import (
    EPMC,
    ENA,
    RUN_FIELDS,
    VAR_FIELDS,
    eligible,
    family_candidate,
    paper_epmc,
    DESIGN,
    PEDIGREE,
    taxon_pattern,
)
from .store import doi, key, link, accession_url, dump

ARCHIVE_DOI = re.compile(
    r"10\.(?:5281/zenodo\.\d+|6084/m9\.figshare\.\d+(?:\.v\d+)?|5061/dryad\.[\w.-]+)",
    re.I,
)


def valid_url(u):
    try:
        return (
            urlsplit(u).scheme in ("https", "http", "ftp")
            and bool(urlsplit(u).hostname)
            and not urlsplit(u).username
        )
    except ValueError:
        return False


def taxon_ok(t, cfg):
    return bool(
        t
        and "homo sapiens" not in t.lower()
        and taxon_pattern(tuple(cfg["taxon_terms"])).search(t)
    )


def stored_text(row, fields):
    return {k: str(row[k])[:2500] for k in fields if row.get(k)}


def paper(db, item, cfg, force=False):
    d = doi(item.get("doi"))
    sid = item["source"] + "/" + item["source_id"]
    canonical = "doi:" + d if d else sid
    matches = []
    for col in ("doi", "pmid", "pmcid"):
        if item.get(col):
            matches.extend(
                r[0]
                for r in db.db.execute(
                    f"SELECT id FROM papers WHERE {col}=?", (item[col],)
                )
            )
    ident = db.get("identifiers", sid)
    if ident:
        matches.append(ident["paper"])
    ids = list(dict.fromkeys(matches))
    if len(ids) > 1:
        # Coalesce articles first identified by distinct indexes, retaining field evidence.
        keep = canonical if canonical in ids else sorted(ids)[0]
        for old in set(ids) - {keep}:
            meta = dict(db.get("papers", old))
            retained = db.get("papers", keep)
            extra = {
                k: v for k, v in meta.items() if k != "id" and v and not retained[k]
            }
            if extra:
                db.put("papers", id=keep, **extra)
            for table_name in (
                "identifiers",
                "observations",
                "documents",
                "links",
                "versions",
            ):
                db.db.execute(
                    f"UPDATE {table_name} SET paper=? WHERE paper=?", (keep, old)
                )
            db.db.execute("DELETE FROM papers WHERE id=?", (old,))
        ids = [keep]
    pid = ids[0] if ids else canonical
    old = db.get("papers", pid)
    if not (
        old
        or force
        or eligible(item.get("title", "") + "\n" + item.get("summary", ""), cfg)
    ):
        return
    vals = stored_text(
        item,
        [
            "doi",
            "pmid",
            "pmcid",
            "title",
            "authors",
            "journal",
            "published",
            "kind",
            "url",
        ],
    )
    # Retain the discovery field without redistributing article abstracts.
    for design, pattern in [
        (
            "pedigree",
            PEDIGREE.pattern,
        ),
        (
            "population",
            r"population|resequenc|genetic diversity|genomic diversity|accessions|domestication|inbred lines|breed diversity",
        ),
    ]:
        hit = next(
            (
                name
                for name in ("title", "summary")
                if re.search(pattern, item.get(name) or "", re.I)
            ),
            None,
        )
        if hit:
            vals.update(
                design_hint=design,
                design_field="abstract" if hit == "summary" else "title",
            )
            break
    if old:
        upgrade = vals.get("design_hint") == "pedigree" and old["design_hint"] != "pedigree"
        if old["design_hint"] == "pedigree" and vals.get("design_hint") == "population":
            vals.pop("design_hint")
            vals.pop("design_field")
        if item["source"] != "Europe PMC":
            vals = {k: v for k, v in vals.items()
                    if not old[k] or (upgrade and k in ("design_hint", "design_field"))}
    if not old:
        vals["fulltext"] = "pending metadata"
    if vals:
        db.put("papers", id=pid, **vals)
    db.put(
        "identifiers", id=sid, paper=pid, source=item["source"], url=item.get("url", "")
    )
    for relation, target in item.get("relations", []):
        db.put(
            "versions",
            id=key(pid, relation, target),
            paper=pid,
            relation=relation,
            target=doi(target),
        )
    doc = item.get("xml_id")
    rev = item.get("revision", "")
    if doc and re.fullmatch(r"(?:PMC|PPR)\d+", doc):
        db.queue(
            "fulltext",
            pid,
            {
                "url": EPMC + "/" + doc + "/fullTextXML",
                "xml_id": doc,
                "paper": pid,
                "revision": rev,
                "pdfs": [u for u in item.get("pdfs", []) if trusted(u)],
                "license": item.get("license", ""),
            },
        )
    elif (
        item.get("jats")
        and trusted(item["jats"])
        and open_license(item.get("license", ""))
    ):
        db.queue(
            "fulltext",
            pid,
            {"url": item["jats"], "paper": pid, "revision": item["source_id"]},
        )
    elif open_license(item.get("license", "")) and any(
        trusted(u) for u in item.get("pdfs", [])
    ):
        db.queue(
            "pdf",
            pid,
            {
                "url": next(u for u in item["pdfs"] if trusted(u)),
                "paper": pid,
                "license": item["license"],
            },
        )
    elif item["source"] != "Europe PMC" and d:
        db.queue("lookup", pid, {"doi": d})
    elif not old or old["fulltext"] == "pending metadata":
        db.put("papers", id=pid, fulltext="open JATS unavailable")
    return pid


def ingest(db, x, cfg, force=False):
    typ = x["type"]
    if typ == "paper":
        if x.get("family_mapping_screen") and not family_candidate(x, cfg):
            return
        return paper(db, x, cfg, force)
    if typ == "deposit":
        if not (force or eligible(x["title"] + "\n" + x.get("summary", ""), cfg)):
            return
        db.put(
            "deposits",
            id=x["id"],
            title=x["title"],
            url=x["url"],
            repository=x["repository"],
            related=dump(x["related"]),
            updated=x.get("updated", ""),
        )
        for rel in x["related"]:
            if rel.get("relation") in (
                "IsSupplementTo",
                "IsDescribedBy",
                "IsPublishedIn",
            ) and doi(rel["id"]):
                d = doi(rel["id"])
                db.queue("lookup", "doi:" + d, {"doi": d})
        if ARCHIVE_DOI.fullmatch(x["id"]):
            db.queue("repository", x["id"], {"doi": x["id"]})
        return
    a = x.get("study_accession", "")
    if not re.fullmatch(r"(PRJ(?:EB|NA|DB)|[SED]RP)\d+", a):
        return
    t = x.get("scientific_name", "")
    title = x.get("study_title", "")
    known = db.get("projects", a)
    broad = (
        x.get("nonhuman_search")
        and DESIGN.search(title)
        and t
        and not t.lower().startswith("homo ")
    )
    if not (taxon_ok(t, cfg) or broad):
        return
    if not (known or force or broad or eligible(title + " " + t, cfg)):
        return
    if typ == "run" and (
        x.get("library_strategy") != "WGS"
        or not re.fullmatch(r"(?:SRR|ERR|DRR)\d+", x.get("run_accession", ""))
    ):
        return
    db.put(
        "projects",
        id=a,
        **(
            {
                "title": title or a,
                "taxon": t,
                "url": accession_url(a),
                "origin": x.get("provider", "ENA"),
            }
            if not known or known["origin"] == "article mention"
            else {"origin": known["origin"]}
        ),
    )
    if typ == "run":
        rid = x.get("run_accession", "")
        fastq = ";".join(
            u if "://" in u else "https://" + u
            for u in x.get("fastq_ftp", "").split(";")
            if u
        )
        v = {"project": a, "taxon": t, "strategy": "WGS"}
        for k, f in [
            ("sample", "sample_accession"),
            ("platform", "instrument_platform"),
            ("md5", "fastq_md5"),
            ("bytes", "fastq_bytes"),
            ("model", "instrument_model"),
            ("layout", "library_layout"),
            ("experiment", "experiment_accession"),
        ]:
            if x.get(f):
                v[k] = x[f]
        if fastq:
            v["fastq"] = fastq
        if str(x.get("base_count", "")).isdigit():
            v["bases"] = int(x["base_count"])
        if v.get("sample"):
            attributes = {
                dest: x[src]
                for dest, src in [
                    ("alias", "sample_alias"),
                    ("sex", "sex"),
                    ("strain", "strain"),
                ]
                if x.get(src)
            }
            db.put(
                "samples",
                id=key(a, v["sample"]),
                project=a,
                accession=v["sample"],
                taxon=t,
                **attributes,
            )
        if (
            v.get("sample")
            and re.fullmatch(r"SAM(?:N|EA|D|C)\d+", v["sample"])
            and re.search(r"pedigree|parent.offspring|trios?", title, re.I)
        ):
            db.queue(
                "biosample",
                a + "/" + v["sample"],
                {"project": a, "sample": v["sample"]},
            )
        db.put("runs", id=rid, **v)
        if not known or known["origin"] == "article mention":
            db.queue("study_refs", a)
    else:
        record = accession_url(x.get("analysis_accession", a))
        for u in x.get("submitted_ftp", "").split(";"):
            if not re.search(r"\.(?:vcf(?:\.gz)?|bcf)$", u, re.I):
                continue
            u = u if "://" in u else "https://" + u
            if valid_url(u):
                db.put(
                    "files",
                    id=key(a, u),
                    project=a,
                    kind="archived variant file",
                    url=u,
                    record=record,
                )


class FileLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.urls = set()

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            u = dict(attrs).get("href") or ""
            if valid_url(u):
                self.urls.add(u)


def archive_jobs(db, acc):
    if re.fullmatch(r"PRJ(?:EB|NA|DB)\d+|[SED]RP\d+", acc):
        for k in ("read_run", "analysis"):
            db.queue(
                "archive", acc + "/" + k, {"accession": acc, "result": k, "offset": 0}
            )
    elif re.fullmatch(r"(?:CRA|GVM)\d+", acc):
        db.queue("ngdc", acc)
    elif re.fullmatch(r"GSE\d+", acc):
        db.queue("geo", acc)


def lookup(db, pid, d, client, cfg):
    u = address(
        EPMC + "/search",
        query='DOI:"' + d + '"',
        resultType="core",
        format="json",
        pageSize=4,
    )
    hits = client.json(u)["resultList"]["result"]
    for hit in hits:
        if doi(hit.get("doi")) == d:
            paper(db, paper_epmc(hit), cfg, force=True)
            return
    raw = client.json("https://api.crossref.org/works/" + quote(d, safe="/"))["message"]
    if doi(raw.get("DOI")) != d:
        raise ValueError("DOI metadata mismatch")
    paper(
        db,
        dict(
            type="paper",
            source="Crossref",
            source_id=d,
            doi=d,
            title=(raw.get("title") or [d])[0],
            authors=", ".join(
                clean(a.get("given", "") + " " + a.get("family", ""))
                for a in raw.get("author", [])
            ),
            journal=(raw.get("container-title") or [""])[0],
            published="-".join(
                str(n).zfill(2)
                for n in raw.get("published", {}).get("date-parts", [[]])[0]
            ),
            kind="preprint" if raw.get("type") == "posted-content" else "publication",
            url="https://doi.org/" + d,
        ),
        cfg,
        force=True,
    )
    found = db.db.execute("SELECT id FROM papers WHERE doi=?", (d,)).fetchone()
    if found:
        db.put("papers", id=found[0], fulltext="open JATS unavailable")


def api_extract(db, pid, root, source, license):
    endpoint = os.environ.get("POPSEQ_EXTRACTOR_URL")
    if not endpoint:
        return
    if urlsplit(endpoint).scheme != "https":
        raise ValueError("Extractor requires HTTPS")
    sections = [
        {"locator": f"body/p[{i}]", "text": text(p)[:4000]}
        for i, p in enumerate(root.findall("./body//p"), 1)
        if re.search(r"sampl|coverage|individual|pedigree|trio", text(p), re.I)
    ][:80]
    token = os.environ.get("POPSEQ_EXTRACTOR_TOKEN")
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token

    # No redirects: credentials belong only to the configured endpoint.
    class Stop(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args):
            return None

    req = urllib.request.Request(
        endpoint,
        data=dump(
            {
                "version": 1,
                "paper": pid,
                "source": source,
                "license": license,
                "sections": sections,
            }
        ).encode(),
        headers=headers,
    )
    with urllib.request.build_opener(Stop()).open(req, timeout=30) as resp:
        result = json.loads(resp.read(500001))
    lookup_text = {s["locator"]: s["text"] for s in sections}
    for fact in result.get("facts", [])[:1000]:
        para = lookup_text.get(fact.get("locator"), "")
        sub = clean(fact.get("subject"))
        value = clean(fact.get("value"))
        attr = fact.get("attribute")
        if (
            sub
            and value
            and sub in para
            and value in para
            and attr
            in (
                "sample",
                "breed",
                "sex",
                "depth",
                "family",
                "sire",
                "dam",
                "assembly",
                "species",
            )
        ):
            observation(
                db,
                pid,
                sub,
                attr,
                value,
                source,
                "API candidate " + fact["locator"],
                license,
            )


PMC_OBJECTS = "https://pmc-oa-opendata.s3.amazonaws.com"


def pmc_objects(client, pmcid):
    if not re.fullmatch(r"PMC\d+", pmcid):
        return {}
    root = xml(
        client.bytes(
            address(PMC_OBJECTS + "/", **{"list-type": 2, "prefix": pmcid + "."})
        )
    )
    if root.findtext("{*}IsTruncated") == "true":
        raise ValueError("PMC object listing truncated")
    revisions = {}
    for obj in root.findall("{*}Contents"):
        match = re.fullmatch(
            re.escape(pmcid) + r"\.(\d+)/([^/]+)", obj.findtext("{*}Key", "")
        )
        if match:
            revisions.setdefault(int(match[1]), {})[match[2]] = (
                PMC_OBJECTS + "/" + quote(match[0])
            )
    return revisions[max(revisions)] if revisions else {}


def pmc_xml(files, pmcid):
    return next(
        (
            u
            for n, u in files.items()
            if re.fullmatch(re.escape(pmcid) + r"\.\d+\.xml", n)
        ),
        None,
    )


def article(db, pid, payload, client):
    url = payload["url"]
    try:
        raw = client.bytes(url)
    except OSError as error:
        pmcid = payload.get("xml_id", "")
        files = pmc_objects(client, pmcid)
        fallback = pmc_xml(files, pmcid)
        if fallback:
            url = fallback
            raw = client.bytes(url)
        elif (
            isinstance(error, HTTPError)
            and error.code in (403, 404, 410)
            and payload.get("pdfs")
            and open_license(payload.get("license", ""))
        ):
            db.queue(
                "pdf",
                pid,
                {
                    "url": payload["pdfs"][0],
                    "paper": pid,
                    "license": payload["license"],
                },
            )
            return
        else:
            raise
    root = parse_jats(db, pid, raw, url)
    if root is None:
        return
    lic = db.get("papers", pid)["license"]
    for row in db.db.execute(
        "SELECT DISTINCT project FROM links WHERE paper=?", (pid,)
    ):
        archive_jobs(db, row[0])
    body = root.find("body")
    linked = [
        el.get("{http://www.w3.org/1999/xlink}href", "") for el in body.iter("ext-link")
    ]
    for d in set(ARCHIVE_DOI.findall(" ".join([text(body), *linked]))):
        d = d.rstrip(".").lower()
        db.queue("repository", key(pid, d), {"doi": d, "paper": pid, "source": url})
    names = supplement_names(root)
    d = db.get("papers", pid)["doi"] or ""
    if d.startswith("10.1186/"):
        for name in names:
            if re.fullmatch(r"[A-Za-z0-9_.-]+_ESM\.(?:xlsx|csv|tsv)", name, re.I):
                u = (
                    "https://static-content.springer.com/esm/"
                    + quote("art:" + d, safe="")
                    + "/MediaObjects/"
                    + quote(name)
                )
                db.queue(
                    "samplefile",
                    key(pid, u),
                    {"paper": pid, "url": u, "name": name, "license": lic},
                )
        names = [
            n
            for n in names
            if not re.fullmatch(r"[A-Za-z0-9_.-]+_ESM\.(?:xlsx|csv|tsv)", n, re.I)
        ]
    if names and payload.get("xml_id", "").startswith("PMC"):
        db.queue(
            "supplements",
            pid,
            {
                "names": names,
                "paper": pid,
                "license": lic,
                "url": EPMC + "/" + payload["xml_id"] + "/supplementaryFiles",
            },
        )
    if os.environ.get("POPSEQ_EXTRACTOR_URL"):
        db.queue("api", key(pid, url), {"paper": pid, "url": url, "license": lic})


def repository(db, p, client):
    d = p["doi"]
    a = client.json("https://api.datacite.org/dois/" + quote(d, safe="/"))["data"][
        "attributes"
    ]
    rights = next(
        (
            open_license(x.get("rightsUri", ""))
            for x in a.get("rightsList", [])
            if open_license(x.get("rightsUri", ""))
        ),
        "",
    )
    db.put(
        "deposits",
        id=d,
        title=a["titles"][0]["title"],
        url="https://doi.org/" + d,
        repository=a.get("publisher", ""),
        related=dump(a.get("relatedIdentifiers", [])),
        updated=a.get("updated", ""),
    )
    if p.get("paper"):
        db.put(
            "versions",
            id=key(p["paper"], d),
            paper=p["paper"],
            relation="mentions dataset",
            target=d,
        )
    files = []
    if d.startswith("10.5281/zenodo."):
        result = client.json("https://zenodo.org/api/records/" + d.split(".")[-1])
        files = [
            (
                f["key"],
                f["links"].get("content") or f["links"].get("self"),
                f.get("size"),
            )
            for f in result.get("files", [])
        ]
    elif "figshare." in d:
        parts = d.split("figshare.")[1].split(".v")
        q = "https://api.figshare.com/v2/articles/" + str(int(parts[0]))
        if len(parts) == 2:
            q += "/versions/" + str(int(parts[1]))
        files = [
            (f["name"], f["downloadUrl"], f.get("size"))
            for f in client.json(q).get("files", [])
        ]
    elif d.startswith("10.5061/dryad."):
        base = "https://datadryad.org"
        record = client.json(base + "/api/v2/datasets/" + quote("doi:" + d, safe=""))
        version = record["_links"]["stash:version"]["href"]
        info = client.json(urljoin(base, version))
        endpoint = urljoin(base, info["_links"]["stash:files"]["href"])
        while endpoint:
            page = client.json(endpoint)
            for f in page["_embedded"]["stash:files"]:
                download = f["_links"].get("stash:download", {}).get("href")
                if download:
                    files.append((f["path"], urljoin(base, download), f.get("size")))
            endpoint = (
                urljoin(base, page["_links"]["next"]["href"])
                if "next" in page["_links"]
                else ""
            )
    for name, url, size in files:
        if not url or not valid_url(url):
            continue
        db.put(
            "deposit_files",
            id=key(d, name, url),
            deposit=d,
            filename=name,
            url=url,
            bytes=size,
            license=rights,
        )
        if (
            rights
            and p.get("paper")
            and re.search(r"(sample|pedigree|metadata|accession|cohort)", name, re.I)
            and name.lower().endswith((".csv", ".tsv", ".xlsx"))
            and size
            and size <= 8_000_000
            and trusted(url)
        ):
            db.queue(
                "samplefile",
                key(p["paper"], url),
                {"paper": p["paper"], "url": url, "name": name, "license": rights},
            )


def process(db, task, client, cfg):
    k = task["kind"]
    target = task["target"]
    p = json.loads(task["payload"])
    if k == "screen_snapshot":
        from .sources import pubmed_records

        ids = p["ids"]
        items = pubmed_records(client, ids)
        found = set()
        accepted = 0
        for item in items:
            if item["pmid"] not in ids:
                raise ValueError("Unexpected PMID in screening batch")
            found.add(item["pmid"])
            if item["kind"] == "retracted publication" or re.search(
                r"bacteri|microbiom|pathogen|virulen|viral|virom|virus|infections?|clinical|antimicrobial|outbreak|patients?",
                item["title"],
                re.I,
            ):
                continue
            if paper(db, item, cfg):
                accepted += 1
        if not found:
            raise ValueError("Empty PubMed screening batch")
        db.put(
            "settings",
            id="screened/" + target,
            value=dump(
                {
                    "retrieved": len(found),
                    "retained": accepted,
                    "unavailable": sorted(set(ids) - found),
                }
            ),
        )
    elif k == "lookup":
        lookup(db, target, p["doi"], client, cfg)
    elif k == "lookup_id":
        query = (
            ("PMCID:" + p["value"])
            if p["field"] == "pmcid"
            else ("SRC:MED AND EXT_ID:" + p["value"])
        )
        out = client.json(
            address(
                EPMC + "/search",
                query=query,
                resultType="core",
                format="json",
                pageSize=3,
            )
        )
        matches = [
            r for r in out["resultList"]["result"] if r.get(p["field"]) == p["value"]
        ]
        if not matches:
            raise ValueError("Identifier not indexed")
        paper(db, paper_epmc(matches[0]), cfg, force=True)
    elif k == "biosample":
        u = "https://www.ebi.ac.uk/biosamples/samples/" + p["sample"]
        record = client.json(u)
        if record.get("accession") != p["sample"]:
            raise ValueError("BioSample accession mismatch")
        for rel in record.get("relationships", []):
            typ = rel.get("type", "")
            if rel.get("source") != p["sample"] or not re.fullmatch(
                r"SAM(?:N|EA|D|C)\d+", rel.get("target", "")
            ):
                continue
            db.put(
                "sample_relations",
                id=key(p["project"], p["sample"], typ, rel["target"]),
                project=p["project"],
                sample=p["sample"],
                relation=typ,
                target=rel["target"],
                source=u,
            )
    elif k == "geo":
        u = address(
            "https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi",
            acc=target,
            targ="self",
            form="text",
            view="quick",
        )
        lines = client.bytes(u).decode(errors="replace").splitlines()
        if not any(l.startswith("^SERIES = " + target) for l in lines):
            raise ValueError("GEO series metadata unavailable")
        for line in lines:
            if line.startswith("!Series_title = "):
                db.put(
                    "projects",
                    id=target,
                    title=line.split(" = ", 1)[1],
                    origin="NCBI GEO",
                    url=accession_url(target),
                )
            if line.startswith("!Series_relation = "):
                for acc in ACCESSION.findall(line):
                    if acc != target:
                        archive_jobs(db, acc)
    elif k == "fulltext":
        if db.get("papers", target):
            article(db, target, p, client)
    elif k == "supplements":
        try:
            bundle = client.bytes(p["url"], 32_000_000)
        except (OSError, ValueError):
            pmcid = p["url"].split("/")[-2]
            matches = pmc_objects(client, pmcid)
            xml_url = pmc_xml(matches, pmcid)
            if not xml_url or not all(n in matches for n in p["names"]):
                raise
            from .extract import article_license

            document = xml(client.bytes(xml_url))
            if article_license(document) != p["license"] or not set(
                p["names"]
            ).issubset(supplement_names(document)):
                raise ValueError("PMC attachment licence or declaration changed")
            for name in p["names"]:
                db.queue(
                    "samplefile",
                    key(target, matches[name]),
                    {
                        "paper": p["paper"],
                        "license": p["license"],
                        "url": matches[name],
                        "name": name,
                    },
                )
            return True
        with permitted_zip(bundle) as z:
            matches = 0
            for info in z.infolist():
                name = info.filename.rsplit("/", 1)[-1]
                if name not in p["names"] or info.file_size > 12_000_000:
                    continue
                spreadsheet(
                    db, p["paper"], z.read(info), name, p["url"], name, p["license"]
                )
                matches += 1
            if not matches:
                raise ValueError(
                    "No declared sample tables located in supplement package"
                )
    elif k == "samplefile":
        spreadsheet(
            db,
            p["paper"],
            client.bytes(p["url"], 8_000_000),
            p["name"],
            p["url"],
            p["name"],
            p["license"],
        )
    elif k == "api":
        root = xml(client.bytes(p["url"]))
        from .extract import article_license

        if article_license(root) != p["license"]:
            raise ValueError("Article licence changed; review extractor task")
        api_extract(db, p["paper"], root, p["url"], p["license"])
    elif k == "pdf":
        from .pdf import extract_pdf

        extract_pdf(
            db, p["paper"], client.bytes(p["url"], 16_000_000), p["url"], p["license"]
        )
        for (a,) in db.db.execute(
            "SELECT DISTINCT project FROM links WHERE paper=?", (p["paper"],)
        ):
            archive_jobs(db, a)
    elif k == "repository":
        repository(db, p, client)
    elif k == "study_refs":
        u = "https://www.ebi.ac.uk/ena/browser/api/xml/" + target
        root = xml(client.bytes(u))
        for xref in root.findall(".//STUDY_LINKS/STUDY_LINK/XREF_LINK"):
            name = xref.findtext("DB", "").upper()
            value = clean(xref.findtext("ID", ""))
            if name not in ("PUBMED", "DOI"):
                continue
            query = (
                "EXT_ID:" + value + " AND SRC:MED"
                if name == "PUBMED" and value.isdigit()
                else ('DOI:"' + doi(value) + '"' if doi(value) else "")
            )
            if not query:
                continue
            resp = client.json(
                address(
                    EPMC + "/search",
                    query=query,
                    resultType="core",
                    format="json",
                    pageSize=3,
                )
            )
            for hit in resp["resultList"]["result"]:
                pid = paper(db, paper_epmc(hit), cfg, force=True)
                link(
                    db,
                    pid,
                    target,
                    "archive literature cross-reference",
                    u,
                    "STUDY_LINK/XREF_LINK",
                )
    elif k == "ngdc":
        u = accession_url(target)
        parser = FileLinks()
        parser.feed(client.bytes(u).decode("utf-8", errors="replace"))
        matching = [
            v
            for v in parser.urls
            if urlsplit(v).hostname in ("download.cncb.ac.cn", "download.big.ac.cn")
            and target.lower() in v.lower()
            and re.search(r"\.(vcf|bcf|fastq|fq)(\.gz)?$", urlsplit(v).path, re.I)
        ]
        if not matching:
            raise ValueError("Public file links unavailable at NGDC landing page")
        for v in matching:
            db.put(
                "files",
                id=key(target, v),
                project=target,
                kind="archive file",
                url=v,
                record=u,
            )
    elif k == "archive":
        acc = p["accession"]
        kind = p["result"]
        fields = RUN_FIELDS if kind == "read_run" else VAR_FIELDS
        data = client.json(
            address(
                ENA + "/filereport",
                accession=acc,
                result=kind,
                fields=fields,
                format="json",
                limit=0,
            )
        )
        if not isinstance(data, list):
            raise ValueError("Unexpected archive file report")
        if kind == "read_run":
            from .directory import census

            census(
                db,
                acc,
                data,
                address(
                    ENA + "/filereport",
                    accession=acc,
                    result=kind,
                    fields=fields,
                    format="tsv",
                    limit=0,
                ),
            )
        for v in data:
            ingest(
                db,
                dict(type="run" if kind == "read_run" else "variant", **v),
                cfg,
                force=True,
            )
    else:
        raise ValueError("Unknown enrichment type")
    return True
