"""Build the public directory from curated cohorts and verified archive counts."""

import csv
import io
import json
import re
from collections import defaultdict
from urllib.parse import urlsplit

from .store import key, accession_url, atomic, link

GROUP_GENERA = {
    "哺乳类": "Sus Bos Capra Ovis Canis Felis Oryctolagus Mus Rattus Monodelphis Macaca Pan Gorilla Pongo Equus Phascolarctos",
    "爬行类": "Aldabrachelys Testudo Anolis",
    "鸟类": "Taeniopygia Tyto Gallus Anas Anser Pygoscelis",
    "鱼类": "Pungitius Gasterosteus Salmo Tautogolabrus",
    "昆虫": "Apis Leptinotarsa Drosophila Bombyx Conogethes",
    "植物": "Oryza Sorghum Glycine Zea Arabidopsis Triticum Hordeum",
    "线虫": "Caenorhabditis",
    "软体动物": "Crassostrea Magallana",
    "头索动物": "Branchiostoma",
}
STRONG = (
    "curated",
    "reviewed cohort",
    "data availability statement",
    "archive literature cross-reference",
)


def census(db, accession, rows, url):
    """Count unique BioSamples only from a complete project-specific WGS response."""
    from .context import save_places

    save_places(db, accession, rows, url)
    sample_ids = set()
    run_ids = set()
    taxa = set()
    by_species = defaultdict(set)
    for r in rows:
        if r.get("study_accession") != accession or r.get("library_strategy") != "WGS":
            continue
        if r.get("library_source") not in ("GENOMIC", "", None):
            continue
        run = r.get("run_accession") or ""
        if not re.fullmatch(r"[SED]RR\d+", run):
            continue
        run_ids.add(run)
        sample = r.get("sample_accession") or ""
        if re.fullmatch(r"SAM(?:EA|D|N|C)\d+", sample):
            sample_ids.add(sample)
        if r.get("scientific_name"):
            taxa.add(r["scientific_name"])
            if sample in sample_ids:
                by_species[r["scientific_name"]].add(sample)
    db.put(
        "archive_census",
        id=accession,
        samples=len(sample_ids),
        runs=len(run_ids),
        taxa=json.dumps(sorted(taxa), ensure_ascii=False),
        source=url,
        sample_groups=json.dumps({k: len(v) for k, v in sorted(by_species.items())}),
    )


def txtfile(path, data):
    b = data.encode("utf8")
    if not path.exists() or path.read_bytes() != b:
        atomic(path, b)


def rows_tsv(path, rows, columns):
    buf = io.StringIO()
    out = csv.DictWriter(
        buf,
        fieldnames=columns,
        delimiter="\t",
        lineterminator="\n",
        extrasaction="ignore",
    )
    out.writeheader()
    out.writerows(rows)
    txtfile(path, "\ufeff" + buf.getvalue())


def reviews(root):
    with (root / "data/cohort-reviews.tsv").open(encoding="utf-8-sig") as f:
        return {r["id"]: r for r in csv.DictReader(f, delimiter="\t")}


def genus_groups(records):
    """A genus reviewed in two conflicting groups cannot classify a new project."""
    assigned = defaultdict(set)
    for group, genera in GROUP_GENERA.items():
        for genus in genera.split():
            assigned[genus].add(group)
    for row in records:
        group = row.get("group")
        if not group or group == "多个类群":
            continue
        for genus in re.findall(
            r"(?:^|[;/·]\s*)([A-Z][a-z]{2,}) (?=[a-z])", row.get("taxon", "")
        ):
            assigned[genus].add(group)
    return {
        name: next(iter(groups))
        for name, groups in assigned.items()
        if len(groups) == 1
    }


def register_reviews(db, root):
    from hashlib import sha256
    from .ingest import archive_jobs

    signature = (
        "2:" + sha256((root / "data/cohort-reviews.tsv").read_bytes()).hexdigest()
    )
    current = db.get("settings", "reviewed_cohorts_hash")
    if current and current["value"] == signature:
        return
    keep = set()
    for row in reviews(root).values():
        doi = row["doi"].strip().lower()
        if not doi:
            continue
        existing = db.db.execute("SELECT id FROM papers WHERE doi=?", (doi,)).fetchone()
        pid = existing[0] if existing else "doi:" + doi
        if not existing:
            db.put(
                "papers",
                id=pid,
                doi=doi,
                title=row.get("title"),
                url="https://doi.org/" + doi,
                kind="publication",
                fulltext="pending metadata",
            )
            db.queue("lookup", pid, {"doi": doi})
        project = row["id"]
        if not db.get("projects", project):
            db.put(
                "projects",
                id=project,
                title=row["title"],
                taxon=row["taxon"],
                url=row["archive"],
                origin="reviewed cohort",
            )
        link(
            db,
            pid,
            project,
            "reviewed cohort",
            "https://doi.org/" + doi,
            row["evidence"],
        )
        keep.add(
            key(
                pid,
                project,
                "reviewed cohort",
                "https://doi.org/" + doi,
                row["evidence"],
            )
        )
        archive_jobs(db, project)
    obsolete = [
        (r[0],)
        for r in db.db.execute("select id from links where relation='reviewed cohort'")
        if r[0] not in keep
    ]
    db.db.executemany("delete from links where id=?", obsolete)
    db.put("settings", id="reviewed_cohorts_hash", value=signature)


def archive_for(r):
    for label, (_, url) in zip(r["en"]["source_labels"], r["sources"]):
        if re.search(
            r"paper|article|code|publication|reporting|release information|study$",
            label,
            re.I,
        ):
            continue
        host = urlsplit(url).hostname or ""
        if (
            host
            and host not in ("pubmed.ncbi.nlm.nih.gov", "pmc.ncbi.nlm.nih.gov")
            and (host != "doi.org" or re.search(r"10\.(5061|5281|6084|57760)/", url))
        ):
            return url
    return ""


def new_record(v):
    identifier = v["id"]
    title = v["title"]
    unit = v["unit"]
    names = {
        "individuals": "个体",
        "accessions": "种质材料",
        "strains": "品系",
        "BioSamples": "归档 BioSample",
        "samples": "样本",
        "genomes": "基因组",
        "genotypes": "基因型材料",
        "VCF samples": "VCF 样本",
    }
    src = [["数据归档", v["archive"]], ["论文", "https://doi.org/" + v["doi"]]]
    labels = ["Data archive", "Publication"]
    if v.get("vcf_url"):
        src.append(["作者变异数据", v["vcf_url"]])
        labels.append("Deposited variants")
    taxon = v["taxon"]
    en = {
        "common": v.get("common") or taxon,
        "taxon": taxon,
        "title": title,
        "summary": v.get("summary") or title,
        "unit": unit,
        "depth": v.get("depth", ""),
        "reference": v.get("reference", ""),
        "source_labels": labels,
    }
    return dict(
        id=identifier,
        common=v.get("common_zh") or taxon,
        taxon=taxon,
        group=v["group"],
        title=v.get("title_zh") or title,
        summary=v.get("summary_zh") or v.get("title_zh") or title,
        count=int(v["n"]),
        unit=names.get(unit, unit),
        design=[v["design"]],
        vcf=bool(v.get("vcf_url")),
        depth=v.get("depth_zh") or en["depth"],
        reference=en["reference"],
        en=en,
        sources=src,
        archive_ids=[identifier],
        runs=0,
        biosamples=0,
        variant_files=0,
        aliases=v["doi"],
    )


def render_directory(db, root):
    from build import Edition, FIELDS

    if not (root / "data/catalog.json").exists():
        return []  # Isolated registry exports can be used without the site catalogue.
    manual = reviews(root)
    old = json.loads((root / "data/catalog.json").read_text())
    ids = {r["id"] for r in old}
    papers = {r["id"]: dict(r) for r in db.db.execute("select * from papers")}
    associated = defaultdict(set)
    for p, project, relation in db.db.execute(
        "select paper,project,relation from links"
    ):
        if relation in STRONG:
            associated[project].add(p)
    doi_ids = {p["doi"]: pid for pid, p in papers.items() if p["doi"]}
    counts = {r["id"]: dict(r) for r in db.db.execute("select * from archive_census")}
    manifests = {r[0] for r in db.db.execute("select distinct project from runs")}
    records = list(old)
    occupied = {a for r in old for a in [r["id"], *r["archive_ids"]]}
    for item in manual.values():
        if item["id"] not in ids:
            records.append(new_record(item))
        occupied.add(item["id"])
        occupied.update(item.get("other_projects", "").split())
    taxonomy = genus_groups(records)
    # New archives enter the directory only after a full census and a paper link.
    for project, c in sorted(counts.items()):
        if project in occupied or c["samples"] < 2:
            continue
        taxa = json.loads(c["taxa"])
        if len(taxa) != 1:
            continue
        group = taxonomy.get(taxa[0].split()[0])
        for pid in sorted(associated[project]):
            p = papers[pid]
            if (
                p["availability"] == "access conditions reported"
                or not group
                or not p["doi"]
                or not p["title"]
                or any(v["doi"] == p["doi"] for v in manual.values())
            ):
                continue
            hint = p.get("design_hint")
            if not hint:
                if re.search(r"pedigree|parent.offspring|\btrios?\b", p["title"], re.I):
                    hint = "pedigree"
                elif re.search(
                    r"population|resequenc|genetic diversity|inbred", p["title"], re.I
                ):
                    hint = "population"
            if not hint:
                continue
            design = "家系" if hint == "pedigree" else "群体"
            row = new_record(
                dict(
                    id=project,
                    doi=p["doi"],
                    taxon=taxa[0],
                    group=group,
                    title=p["title"],
                    design=design,
                    n=c["samples"],
                    unit="BioSamples",
                    archive=accession_url(project),
                )
            )
            records.append(row)
            break
    evidence = defaultdict(list)
    for row in db.db.execute(
        "select paper,subject,attribute,metric,value,source,locator,license from observations where attribute='depth' order by paper,subject,source,locator"
    ):
        evidence[row["paper"]].append(dict(row))
    folder = root / "data/datasets"
    previous_index = folder / "index.json"
    old_ids = (
        {r["id"] for r in json.loads(previous_index.read_text())}
        if previous_index.exists()
        else set()
    )
    assigned = defaultdict(list)
    from .context import collection_context, study_context

    context_index = collection_context(db, root)
    directory = []
    current_context_files = set()
    for r in records:
        v = manual.get(r["id"], {})
        r["archive_url"] = v.get("archive") or archive_for(r)
        if v.get("depth"):
            r["en"]["depth"] = v["depth"]
            r["depth"] = v["depth_zh"] or v["depth"]
        if v.get("reference"):
            r["reference"] = r["en"]["reference"] = v["reference"]
        c = counts.get(r["id"])
        if c and c["samples"] and v.get("unit") == "BioSamples":
            r["count"] = c["samples"]
        if "runs" in r["en"]["unit"].lower():
            r["count"] = c["samples"] if c else r["biosamples"]
            r["en"]["unit"] = "BioSamples"
            r["unit"] = "归档 BioSample"
        r["evidence_links"] = []
        pidset = set(associated[r["id"]])
        if v.get("doi") in doi_ids:
            pidset.add(doi_ids[v["doi"]])
        r["paper_dois"] = sorted(
            {papers[p]["doi"] for p in pidset if papers[p]["doi"]}
            | ({v["doi"]} if v.get("doi") else set())
        )
        r["paper_ids"] = sorted(pidset)
        primary = {
            p
            for p in pidset
            if any(
                (papers[p]["doi"] and papers[p]["doi"] in u.lower())
                or (papers[p]["pmcid"] and papers[p]["pmcid"] in u)
                for _, u in r["sources"]
            )
        }
        r["context"] = study_context(context_index, r, primary)

        context_dir = folder / "context"
        stem = key("dataset", r["id"])[:24]
        locations = [
            dict(
                source=g["source"],
                table=g["table"],
                locality=p["name"],
                latitude=p["lat"],
                longitude=p["lon"],
                count=p["n"],
            )
            for g in r["context"]["geography"]
            for p in g["places"]
        ]
        if locations:
            filename = stem + "-geography.tsv"
            current_context_files.add(filename)
            rows_tsv(
                context_dir / filename,
                locations,
                ["source", "table", "locality", "latitude", "longitude", "count"],
            )
            r["evidence_links"].append(
                [
                    "Sampling locations · TSV",
                    "{assets}data/datasets/context/" + filename,
                ]
            )
        edges = [
            dict(
                source=" | ".join(f.get("evidence_urls", [f["source"]])),
                table=f["table"],
                family=f["family"],
                sire=f["sire"],
                dam=f["dam"],
                other_parents=" | ".join(f.get("parents", [])),
                offspring=child,
            )
            for f in r["context"]["pedigree"]
            for child in f["children"]
        ]
        if edges:
            filename = stem + "-pedigree.tsv"
            current_context_files.add(filename)
            rows_tsv(
                context_dir / filename,
                edges,
                [
                    "source",
                    "table",
                    "family",
                    "sire",
                    "dam",
                    "other_parents",
                    "offspring",
                ],
            )
            r["evidence_links"].append(
                ["Pedigree · TSV", "{assets}data/datasets/context/" + filename]
            )
        r["locator"] = v.get("evidence", "")
        if c and c.get("sample_groups"):
            r["species_counts"] = json.loads(c["sample_groups"])
            if len(r["species_counts"]) > 1:
                filename = key("census", r["id"])[:24] + "-species.tsv"
                rows_tsv(
                    folder / filename,
                    [
                        dict(species=k, biosamples=n, source=c["source"])
                        for k, n in r["species_counts"].items()
                    ],
                    ["species", "biosamples", "source"],
                )
                r["evidence_links"].append(
                    [
                        f"{len(r['species_counts'])} taxa · BioSample counts · TSV",
                        "{assets}data/datasets/" + filename,
                    ]
                )
        if c and c["runs"]:
            r["evidence_links"].append(
                [f"ENA · {c['samples']} BioSamples / {c['runs']} WGS runs", c["source"]]
            )
        if r["id"] in manifests and r["id"] not in ids:
            slug = key("project", r["id"])[:24]
            r["evidence_links"].append(
                [
                    "Run / FASTQ · TSV",
                    "{assets}data/discovery/records/" + slug + "-runs.tsv",
                ]
            )
            r["evidence_links"].append(
                ["BioSample · archive", "../records/" + slug + ".html"]
            )
        eligible = bool(r["count"] and r["taxon"] and r["archive_url"])
        for pid in sorted(pidset):
            slug = key("paper", pid)[:24]
            r["evidence_links"].append(
                [papers[pid]["title"] or pid, "../records/" + slug + ".html"]
            )
            if evidence[pid]:
                r["evidence_links"].append(
                    [
                        f"Depth · {len({x['subject'] for x in evidence[pid]})} IDs · TSV",
                        ("{assets}data/datasets/" + slug + "-depth.tsv"),
                    ]
                )
            if eligible:
                assigned[pid].append(r["id"])
        if eligible:
            directory.append(r)
    for prior in (folder / "context").glob("*.tsv"):
        if (
            re.fullmatch(r"[0-9a-f]{24}-(geography|pedigree)\.tsv", prior.name)
            and prior.name not in current_context_files
            and not prior.is_symlink()
        ):
            prior.unlink()
    dataset_by_id = {r["id"]: r for r in directory}
    reviewrows = []
    for pid, p in sorted(papers.items()):
        slug = key("paper", pid)[:24]
        if evidence[pid]:
            rows_tsv(
                folder / (slug + "-depth.tsv"),
                evidence[pid],
                [
                    "subject",
                    "attribute",
                    "metric",
                    "value",
                    "source",
                    "locator",
                    "license",
                ],
            )
        links = [dataset_by_id[i] for i in sorted(assigned[pid])]
        units = [f"{r['count']} {r['en']['unit']}" for r in links]
        reviewrows.append(
            dict(
                species=" | ".join(r["en"]["taxon"] for r in links),
                sample_counts=" | ".join(units),
                archives=" | ".join(r["archive_url"] for r in links),
                status="directory linked"
                if links
                else (
                    "access conditions reported"
                    if p.get("availability") == "access conditions reported"
                    else "awaiting cohort verification"
                ),
                depth_table=(slug + "-depth.tsv") if evidence[pid] else "",
                article=pid,
                doi=p["doi"],
                title=p["title"],
                fulltext=p["fulltext"],
                datasets=" | ".join(sorted(assigned[pid])),
                availability=p.get("availability"),
                availability_location=p.get("availability_location"),
                sources=p["url"],
                sample_depth_ids=len({x["subject"] for x in evidence[pid]}),
                documents=db.db.execute(
                    "select count(*) from documents where paper=?", (pid,)
                ).fetchone()[0],
            )
        )
    valid_depth = {
        key("paper", pid)[:24] + "-depth.tsv" for pid in evidence if evidence[pid]
    }
    for path in folder.glob("*-depth.tsv"):
        if path.name not in valid_depth:
            path.unlink()
    rows_tsv(
        folder / "articles.tsv",
        reviewrows,
        [
            "article",
            "doi",
            "title",
            "fulltext",
            "availability",
            "availability_location",
            "datasets",
            "species",
            "sample_counts",
            "archives",
            "status",
            "sample_depth_ids",
            "depth_table",
            "documents",
            "sources",
        ],
    )
    public = [
        dict(
            id=r["id"],
            species=r["en"]["taxon"],
            title=r["en"]["title"],
            count=r["count"],
            unit=r["en"]["unit"],
            archive_url=r["archive_url"],
            design=r["design"],
            depth=r["en"]["depth"],
            reference=r["en"]["reference"],
            articles=r["paper_dois"],
            evidence=r["locator"],
            archive_species_counts=r.get("species_counts", {}),
            geography=False,
            sampling_metadata=bool(r["context"]["geography"]),
            pedigree_view="sample links"
            if r["context"]["pedigree"]
            else "study design"
            if r["context"]["design"]
            else "",
        )
        for r in directory
    ]
    withheld = [
        dict(
            id=r["id"],
            species=r["taxon"],
            missing=", ".join(
                k
                for k, v in [
                    ("sample count", r["count"]),
                    ("archive URL", r["archive_url"]),
                    ("species", r["taxon"]),
                ]
                if not v
            ),
        )
        for r in records
        if r not in directory
    ]
    rows_tsv(folder / "incomplete.tsv", withheld, ["id", "species", "missing"])
    txtfile(
        folder / "index.json", json.dumps(public, ensure_ascii=False, indent=2) + "\n"
    )
    photos = json.loads((root / "data/photos.json").read_text())
    for lang in ("en", "zh"):
        ed = Edition(lang, directory, photos, root=root)
        t = ed.t
        ed.browse(
            "index.html", t("Dataset directory", "数据集目录"), "", directory, True
        )
        for page, tag, en, zh in [
            ("population", "群体", "Population datasets", "群体数据"),
            ("pedigree", "家系", "Pedigree datasets", "家系数据"),
        ]:
            ed.browse(
                page + ".html",
                t(en, zh),
                t(
                    "Explore studies, sequencing depth and source archives.",
                    "查看研究、测序深度及原始归档。",
                ),
                [r for r in directory if tag in r["design"]],
            )
        for r in records:
            ed.detail(r)
        rows_tsv(
            root / ed.tsv, [dict(zip(FIELDS, ed.fmt(r))) for r in directory], FIELDS
        )
    for stale in old_ids - {r["id"] for r in records}:
        if re.fullmatch(r"(?:PRJ(?:EB|NA|DB)|[SED]RP)\d+", stale):
            for folder in (root / "studies", root / "zh/studies"):
                page = folder / (stale + ".html")
                if page.is_file() and not page.is_symlink():
                    page.unlink()
    return directory


def export_directory(connection, root):
    """Include the published dataset projection and its article links in SQLite."""
    folder = root / "data/datasets"
    with (folder / "index.json").open(encoding="utf8") as f:
        rows = json.load(f)
    connection.executescript("""
        CREATE TABLE dataset_directory (
            id TEXT PRIMARY KEY, species TEXT NOT NULL, title TEXT, sample_count INTEGER NOT NULL,
            sample_unit TEXT NOT NULL, archive_url TEXT NOT NULL, depth TEXT, reference_genome TEXT,
            design TEXT, evidence_location TEXT);
        CREATE TABLE dataset_articles (
            dataset TEXT REFERENCES dataset_directory(id), paper TEXT REFERENCES papers(id),
            PRIMARY KEY(dataset,paper));
    """)
    connection.executemany(
        "INSERT INTO dataset_directory VALUES (?,?,?,?,?,?,?,?,?,?)",
        [
            (
                r["id"],
                r["species"],
                r["title"],
                r["count"],
                r["unit"],
                r["archive_url"],
                r["depth"],
                r["reference"],
                " | ".join(r["design"]),
                r["evidence"],
            )
            for r in rows
        ],
    )
    with (folder / "articles.tsv").open(encoding="utf-8-sig") as f:
        for article in csv.DictReader(f, delimiter="\t"):
            connection.executemany(
                "INSERT INTO dataset_articles VALUES (?,?)",
                [
                    (d, article["article"])
                    for d in article["datasets"].split(" | ")
                    if d
                ],
            )
