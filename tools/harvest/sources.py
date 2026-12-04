"""Discovery adapters. Each page returns normalized records and an opaque next cursor."""

from datetime import date, timedelta
import re
from functools import lru_cache
from .net import address
from .extract import clean, text, xml
from .store import doi

EPMC = "https://www.ebi.ac.uk/europepmc/webservices/rest"
ENA = "https://www.ebi.ac.uk/ena/portal/api"
NCBI = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
PAGESIZE = 100
GENOMICS = re.compile(
    r"whole[ -]genome|resequen|re-sequen|\bWGS\b|genom(?:e|ic)|hapmap|genotyp", re.I
)
DESIGN = re.compile(
    r"pedigree|parent.?offspring|famil(?:y|ies)|\btrios?\b|full.?sib|population|breeds?|landrace|diversity|divergence|domestication|germline mutation|de novo mutation|accessions|inbred|recombination",
    re.I,
)


# Strong study-design language shared by daily discovery and historical screening.
PEDIGREE = re.compile(
    r"\b(?:pedigrees?|trios?|nuclear famil(?:y|ies)|(?:full|half)[ -]sib(?:s|lings?)?"
    r"|(?:controlled|mapping|reciprocal|F[12])[ -]cross(?:es)?|intercross(?:es)?"
    r"|mapping famil(?:y|ies)|recombinant inbred|segregating (?:famil(?:y|ies)|population)"
    r"|parent(?:al)?[–— /-]{1,4}(?:offspring|progeny))\b", re.I
)
INHERITANCE = re.compile(
    r"\b(?:meiotic recombination|recombination (?:maps?|rates?|landscapes?)"
    r"|cross[ -]?overs?|linkage map(?:s|ping)?|de novo mutations?|germline mutations?)\b", re.I
)
WHOLE_GENOME = re.compile(
    r"whole[ -]genome[ -](?:re)?sequenc\w*|genome[ -]resequenc\w*|whole genomes\b|\bWGS\b", re.I
)


def family_mapping_signal(text):
    return bool(PEDIGREE.search(text) and (INHERITANCE.search(text) or WHOLE_GENOME.search(text)))


@lru_cache(maxsize=32)
def taxon_pattern(terms):
    words = sorted({x for x in terms if x}, key=len, reverse=True)
    return re.compile(
        r"(?<!\w)(?:" + "|".join(map(re.escape, words)) + r")(?!\w)"
        if words
        else r"(?!)",
        re.I,
    )


def eligible(s, cfg):
    title, _, description = s.partition("\n")
    if re.search(
        r"gene family|protein family|patients?|syndromes?|clinical trial|human subjects",
        title,
        re.I,
    ):
        return False
    return bool(
        (GENOMICS.search(s) or INHERITANCE.search(s))
        and (DESIGN.search(s) or family_mapping_signal(s))
        and taxon_pattern(tuple(cfg["taxon_terms"])).search(s)
    )


def family_candidate(item, cfg):
    """A taxon in the title or experimental context supports the family-design hit."""
    title, abstract = item.get("title") or "", item.get("summary") or ""
    combined = title + "\n" + abstract
    if not family_mapping_signal(combined) or not eligible(combined, cfg):
        return False
    taxa = taxon_pattern(tuple(cfg["taxon_terms"]))
    if taxa.search(title):
        return True
    for sentence in re.split(r"(?<=[.!?])\s+", abstract):
        subject_text = re.sub(r"\b[\w-]+\s+(?:ortholog(?:ue)?s?|homolog(?:ue)?s?)\b", "", sentence, flags=re.I)
        if taxa.search(subject_text) and (PEDIGREE.search(subject_text) or WHOLE_GENOME.search(subject_text)):
            return True
    return False


def paper_epmc(x):
    src = x.get("source", "MED")
    aid = x.get("id", "")
    return dict(
        type="paper",
        source="Europe PMC",
        source_id=src + ":" + aid,
        doi=doi(x.get("doi")),
        pmid=x.get("pmid") or (aid if src == "MED" else ""),
        pmcid=x.get("pmcid", ""),
        title=clean(x.get("title")),
        authors=x.get("authorString", ""),
        journal=x.get("journalTitle")
        or x.get("journalInfo", {}).get("journal", {}).get("title", ""),
        published=x.get("firstPublicationDate", ""),
        kind="preprint" if src == "PPR" else "publication",
        url="https://europepmc.org/article/" + src + "/" + aid,
        summary=x.get("abstractText", ""),
        revision=x.get("dateOfRevision", ""),
        xml_id=x.get("pmcid")
        or (aid if src == "PPR" and x.get("hasFullText") == "Y" else ""),
        pdfs=[
            u["url"]
            for u in x.get("fullTextUrlList", {}).get("fullTextUrl", [])
            if u.get("documentStyle", "").lower() == "pdf"
            and u.get("availabilityCode") == "OA"
            and u.get("url")
        ],
        license=x.get("license", ""),
        supp=x.get("hasSuppl") == "Y",
    )


def epmc(client, start, end, cursor, mode, cfg, query_key="literature_query"):
    dates = (
        f"FIRST_PDATE:[{start} TO {end}]"
        if mode == "history"
        else f"(FIRST_IDATE:[{start} TO {end}] OR UPDATE_DATE:[{start} TO {end}])"
    )
    query = f"({cfg[query_key]}) AND {dates}"
    page_size = 25 if query_key == "family_mapping_query" else PAGESIZE
    page = client.json(
        address(
            EPMC + "/search",
            query=query,
            resultType="core",
            format="json",
            pageSize=page_size,
            cursorMark=cursor or "*",
        )
    )
    raw = page["resultList"]["result"]
    nxt = page.get("nextCursorMark", "")
    papers = [paper_epmc(x) for x in raw]
    if query_key == "family_mapping_query":
        for item in papers:
            item["family_mapping_screen"] = True
    return papers, nxt if len(
        raw
    ) == page_size and nxt and nxt != cursor else ""


def crossref(client, start, end, cursor, mode, cfg):
    datefield = "pub-date" if mode == "history" else "index-date"
    filters = f"from-{datefield}:{start},until-{datefield}:{end}"
    raw = client.json(
        address(
            "https://api.crossref.org/works",
            **{
                "query.bibliographic": cfg["crossref_query"],
                "filter": filters,
                "rows": PAGESIZE,
                "offset": int(cursor or 0),
            },
        )
    )["message"]
    items = []
    for x in raw["items"]:
        if x.get("type") not in ("journal-article", "posted-content"):
            continue
        d = doi(x.get("DOI"))
        if not d:
            continue
        parts = (x.get("published", {}).get("date-parts") or [[]])[0]
        items.append(
            dict(
                type="paper",
                source="Crossref",
                source_id=d,
                doi=d,
                title=(x.get("title") or [""])[0],
                authors=", ".join(
                    clean(a.get("given", "") + " " + a.get("family", a.get("name", "")))
                    for a in x.get("author", [])
                ),
                journal=(x.get("container-title") or [""])[0],
                published="-".join(str(v).zfill(2) for v in parts),
                kind="preprint" if x["type"] == "posted-content" else "publication",
                url="https://doi.org/" + d,
                summary=x.get("abstract", ""),
                relations=[
                    (relation, entry["id"])
                    for relation, entries in x.get("relation", {}).items()
                    for entry in entries
                    if entry.get("id-type") == "doi" and doi(entry.get("id"))
                ],
            )
        )
    return items, str(int(cursor or 0) + len(raw["items"])) if len(
        raw["items"]
    ) == PAGESIZE else ""


def biorxiv(client, start, end, cursor, mode, cfg, server="biorxiv"):
    pos = int(cursor or 0)
    raw = client.json(
        f"https://api.biorxiv.org/details/{server}/{start}/{end}/{pos}/json"
    )
    msg = raw["messages"][0]
    if msg.get("status") not in ("ok", "no posts found"):
        raise ValueError("bioRxiv: " + str(msg.get("status")))
    entries = raw.get("collection", [])
    items = []
    for x in entries:
        d = doi(x.get("doi"))
        if not d:
            continue
        items.append(
            dict(
                type="paper",
                source=server,
                source_id=d + "v" + str(x.get("version", 1)),
                doi=d,
                title=x["title"],
                summary=x.get("abstract", ""),
                authors=x.get("authors", ""),
                journal=server,
                published=x["date"],
                kind="preprint",
                url="https://doi.org/" + d,
                jats=x.get("jatsxml", ""),
                license=x.get("license", ""),
                relations=[("is-preprint-of", x["published"])]
                if doi(x.get("published"))
                else [],
            )
        )
    return items, str(pos + len(entries)) if entries and pos + len(entries) < int(
        msg.get("total", 0)
    ) else ""


def datacite(client, start, end, cursor, mode, cfg):
    field = "created" if mode == "history" else "updated"
    q = f"types.resourceTypeGeneral:Dataset AND {field}:[{start}T00:00:00Z TO {end}T23:59:59Z] AND ({cfg['dataset_query']})"
    url = cursor or address(
        "https://api.datacite.org/dois",
        query=q,
        **{"page[size]": PAGESIZE, "page[cursor]": 1},
    )
    raw = client.json(url)
    items = []
    for record in raw["data"]:
        a = record["attributes"]
        d = doi(a["doi"])
        if not d:
            continue
        items.append(
            dict(
                type="deposit",
                source="DataCite",
                id=d,
                title=a["titles"][0]["title"],
                summary=" ".join(
                    t.get("description", "") for t in a.get("descriptions", [])
                ),
                url="https://doi.org/" + d,
                repository=a.get("publisher", ""),
                updated=a.get("updated", ""),
                related=[
                    {
                        "relation": e.get("relationType", ""),
                        "id": e.get("relatedIdentifier", ""),
                    }
                    for e in a.get("relatedIdentifiers", [])
                    if e.get("relatedIdentifierType") == "DOI"
                ],
            )
        )
    return items, raw.get("links", {}).get("next") or ""


RUN_FIELDS = "study_accession,study_title,run_accession,sample_accession,sample_alias,scientific_name,tax_id,library_strategy,instrument_platform,instrument_model,library_layout,experiment_accession,base_count,fastq_ftp,fastq_md5,fastq_bytes,sex,strain,country,location,lat,lon"
VAR_FIELDS = "study_accession,study_title,analysis_accession,analysis_title,scientific_name,submitted_ftp"


def ena_page(client, start, end, cursor, mode, cfg, variants=False):
    # ENA search does not implement numeric offsets. Use complete, bounded
    # day slices (and taxon slices if a day is large). Never advance on overflow.
    when, _, shard = (cursor or start).partition("/")
    tomorrow = (date.fromisoformat(when) + timedelta(days=1)).isoformat()
    dateq = f"first_public>={when} AND first_public<{tomorrow}"
    if mode == "daily":
        dateq = f"(({dateq}) OR (last_updated>={when} AND last_updated<{tomorrow}))"
    taxa = cfg["archive_taxa"] if not shard else [cfg["archive_taxa"][int(shard)]]
    tree = " OR ".join("tax_tree(" + str(int(i)) + ")" for i in taxa)
    q = f"({tree}) AND ({dateq})"
    if not variants:
        q += ' AND library_strategy="WGS" AND library_source="GENOMIC"'
    kind = "analysis" if variants else "read_run"
    endpoint = address(
        ENA + "/search",
        result=kind,
        query=q,
        fields=VAR_FIELDS if variants else RUN_FIELDS,
        format="json",
        limit=0,
    )
    try:
        raw = client.json(endpoint)
    except ValueError as error:
        if not shard and "exceeds" in str(error):
            return [], when + "/0"
        raise
    if not isinstance(raw, list):
        raise ValueError("Unexpected ENA response")
    nxt = tomorrow if tomorrow <= end else ""
    if shard and int(shard) + 1 < len(cfg["archive_taxa"]):
        nxt = when + "/" + str(int(shard) + 1)
    return [dict(type="variant" if variants else "run", **r) for r in raw], nxt


def sra(client, start, end, cursor, mode, cfg):
    # Attribute deposited/modified records by SRX/Run; INSDC accessions coalesce with ENA.
    pos = int(cursor or 0)
    a = start.replace("-", "/")
    b = end.replace("-", "/")
    term = (
        cfg["sra_query"] + f' AND ("{a}"[MDAT] : "{b}"[MDAT])'
        if mode == "daily"
        else cfg["sra_query"] + f' AND ("{a}"[PDAT] : "{b}"[PDAT])'
    )
    out = client.json(
        address(
            NCBI + "/esearch.fcgi",
            db="sra",
            term=term,
            retmode="json",
            retstart=pos,
            retmax=40,
        )
    )["esearchresult"]
    if out.get("errorlist"):
        raise ValueError("SRA query failed: " + str(out["errorlist"])[:180])
    ids = out["idlist"]
    if not ids:
        return [], ""
    root = xml(
        client.bytes(
            address(
                NCBI + "/efetch.fcgi",
                db="sra",
                id=",".join(ids),
                rettype="full",
                retmode="xml",
            ),
            cap=25_000_000,
        )
    )
    items = []
    for pack in root.iter("EXPERIMENT_PACKAGE"):
        study = pack.find("STUDY")
        sample = pack.find("SAMPLE")
        if study is None or sample is None:
            continue

        def ext(el, prefix):
            for elt in el.findall("./IDENTIFIERS/EXTERNAL_ID"):
                if (elt.text or "").startswith(prefix):
                    return elt.text
            return el.get("accession", "")

        for run in pack.findall("./RUN_SET/RUN"):
            items.append(
                dict(
                    type="run",
                    study_accession=ext(study, "PRJ"),
                    study_title=study.findtext("DESCRIPTOR/STUDY_TITLE", ""),
                    scientific_name=sample.findtext("SAMPLE_NAME/SCIENTIFIC_NAME", ""),
                    sample_accession=ext(sample, "SAM"),
                    sample_alias=sample.get("alias", ""),
                    run_accession=run.get("accession", ""),
                    library_strategy=pack.findtext(
                        "./EXPERIMENT/DESIGN/LIBRARY_DESCRIPTOR/LIBRARY_STRATEGY", ""
                    ),
                    base_count=run.get("total_bases", ""),
                    provider="NCBI SRA",
                    nonhuman_search=True,
                )
            )
    return items, str(pos + len(ids)) if pos + len(ids) < int(out["count"]) else ""


def pubmed(client, start, end, cursor, mode, cfg):
    offset = int(cursor or 0)
    interval = f'("{start.replace("-", "/")}"[{{}}] : "{end.replace("-", "/")}"[{{}}])'
    dates = (
        interval.format("dp", "dp")
        if mode == "history"
        else "("
        + interval.format("edat", "edat")
        + " OR "
        + interval.format("mdat", "mdat")
        + ")"
    )
    params = dict(
        db="pubmed",
        term="(" + cfg["pubmed_query"] + ") AND " + dates,
        retmode="json",
        retmax=50,
        retstart=offset,
    )
    search = client.json(address(NCBI + "/esearch.fcgi", **params))["esearchresult"]
    if any(search.get("errorlist", {}).values()):
        raise ValueError("PubMed rejected a search term")
    if int(search["count"]) > 9999:
        raise ValueError("PubMed window exceeds ESearch capacity; narrow the search")
    ids = search["idlist"]
    if not ids:
        return [], ""
    items = pubmed_records(client, ids)
    return items, str(offset + len(ids)) if offset + len(ids) < int(
        search["count"]
    ) else ""


def pubmed_records(client, ids):
    root = xml(
        client.bytes(
            address(NCBI + "/efetch.fcgi", db="pubmed", id=",".join(ids), retmode="xml")
        )
    )
    items = []
    for rec in root.findall("PubmedArticle"):
        pmid = rec.findtext("MedlineCitation/PMID", "")
        article = rec.find("MedlineCitation/Article")
        if article is None or not pmid:
            continue
        aid = {
            v.get("IdType"): v.text
            for v in rec.findall("PubmedData/ArticleIdList/ArticleId")
        }
        pd = article.find("ArticleDate")
        if pd is None:
            pd = article.find("Journal/JournalIssue/PubDate")
        datevalue = (
            "-".join(
                text(pd.find(f))
                for f in ("Year", "Month", "Day")
                if pd.find(f) is not None
            )
            if pd is not None
            else ""
        )
        kinds = [
            text(t) for t in article.findall("PublicationTypeList/PublicationType")
        ]
        items.append(
            dict(
                type="paper",
                source="PubMed",
                source_id=pmid,
                pmid=pmid,
                doi=doi(aid.get("doi")),
                pmcid=aid.get("pmc", ""),
                xml_id=aid.get("pmc", ""),
                title=text(article.find("ArticleTitle")),
                summary=text(article.find("Abstract")),
                published=datevalue,
                journal=text(article.find("Journal/Title")),
                authors=", ".join(
                    clean(
                        a.findtext("ForeName", "")
                        + " "
                        + a.findtext("LastName", a.findtext("CollectiveName", ""))
                    )
                    for a in article.findall("AuthorList/Author")
                ),
                kind="retracted publication"
                if "Retracted Publication" in kinds
                else "preprint"
                if "Preprint" in kinds
                else "publication",
                url="https://pubmed.ncbi.nlm.nih.gov/" + pmid + "/",
            )
        )
    return items


SOURCES = {
    "pubmed": pubmed,
    "medrxiv": lambda *args: biorxiv(*args, server="medrxiv"),
    "europepmc": epmc,
    "epmc_family_maps": lambda *args: epmc(*args, query_key="family_mapping_query"),
    "crossref": crossref,
    "biorxiv": biorxiv,
    "datacite": datacite,
    "ena_runs": ena_page,
    "ena_variants": lambda *a: ena_page(*a, variants=True),
    "sra": sra,
}
