"""Extract traceable facts from licensed JATS, delimited tables and XLSX supplements."""

import hashlib
import csv
import io
import re
import zipfile
from xml.etree import ElementTree as ET
from urllib.parse import urlsplit

from .store import key, link

ACCESSION = re.compile(
    r"(?<![A-Za-z0-9])(?:PRJ(?:NA|EB|DB|CA)\d{3,}|(?:[SED]RP|CRA|GVM|CNP|GSE)\d{4,})(?![A-Za-z0-9])",
    re.I,
)
MAX_ROWS = 50000
FIELDS = {
    "sample": [
        "sample",
        "sample id",
        "sample name",
        "sample alias",
        "individual",
        "individual id",
        "sample identifier",
        "animal id",
        "ringid",
        "proband",
        "child",
        "offspring",
        "specimen id",
        "strain id",
        "biosample",
        "sample accession",
        "sample no",
        "accession id",
        "sample code",
        "animal",
        "identifier",
        "bird id",
        "strain name",
        "sample number",
        "sampleid",
        "individual name",
        "accession name",
        "ind",
        "id in vcf",
        "3k dna iris unique id",
        "accession",
        "individual code",
        "dna id",
    ],
    "biosample": ["biosample", "biosample accession", "sample accession", "biosam id"],
    "run": [
        "run",
        "run accession",
        "sra run",
        "sra accession",
        "run ids",
        "err",
        "srr",
    ],
    "sex": ["sex", "gender"],
    "species": ["species", "scientific name", "organism"],
    "breed": ["breed", "population", "population name", "strain", "pop"],
    "family": ["family", "family id", "pedigree", "pedigree id", "family alias"],
    "sire": ["sire", "father", "paternal id", "father id"],
    "dam": ["dam", "mother", "maternal id", "mother id"],
    "depth": [
        "depth",
        "mean depth",
        "average depth",
        "sequencing depth",
        "mean coverage",
        "average coverage",
        "effectiveautosomalmeancoverage",
        "sequencing depth x",
        "depth x",
        "depth fold",
        "average sequencing depth",
        "mean sequencing depth",
        "coverage x",
        "sequencing coverage x",
        "depth of coverage",
        "average sequencing depth x",
        "mean depth x",
        "sequence depth",
        "mean mapping depth",
        "effective autosomal mean coverage",
        "mapping coverage",
        "meandp",
        "resequencing depth",
        "mapping depth",
    ],
    "coverage (as labelled)": ["coverage"],
    "latitude": [
        "latitude",
        "sampling latitude",
        "latitude animal",
        "latitude of collection",
        "latitude n",
    ],
    "longitude": [
        "longitude",
        "sampling longitude",
        "longitude animal",
        "longitude of collection",
        "longitude e",
    ],
    "collection locality": [
        "location",
        "sampling location",
        "collection site",
        "sampling site",
        "country",
        "country origin updated",
        "country origin supplied",
        "sampling place",
        "geographic origin",
        "country of origin",
        "sampling site name",
    ],
    "read pairs": ["read pairs", "number of read pairs"],
    "sequenced bases": ["total bases", "clean bases", "number of bases"],
    "platform": ["sequencing platform", "sequencer", "platform"],
    "assembly": ["assembly", "genome assembly", "reference genome"],
}


def xml(data):
    if b"<!ENTITY" in data.upper():
        raise ValueError("Entity declarations are unsupported")
    return ET.fromstring(data)


def clean(text):
    return " ".join(str(text or "").split())


def text(el):
    return clean("".join(el.itertext())) if el is not None else ""


def accession_text(el):
    # Inline reference numbers immediately following an accession are not part of its ID.
    if el is None:
        return ""
    parts = [el.text or ""]
    for child in el:
        if child.tag == "xref" and child.get("ref-type") == "bibr":
            parts.append(" ")
        elif child.tag in ("td", "th", "tr", "table", "table-wrap", "p", "sup"):
            parts.extend([" ", accession_text(child), " "])
        else:
            parts.append(accession_text(child))
        parts.append(child.tail or "")
    return "".join(parts)


def shorttag(e):
    return e.tag.split("}")[-1]


def open_license(s):
    v = clean(s).lower().strip().replace("_", "-")
    url = re.search(
        r"https?://creativecommons\.org/(licenses/(by(?:-sa)?)/(\d\.\d)|publicdomain/zero/(\d\.\d))(/|$)",
        v,
    )
    if url:
        return "CC0" if url[4] else ("CC " + url[2].upper() + " " + url[3])
    plain = re.fullmatch(r"cc[ -]?(0|by(?:[ -]sa)?)(?:[ -](\d\.\d))?", v)
    if plain:
        return (
            "CC0"
            if plain[1] == "0"
            else "CC "
            + plain[1].upper().replace(" ", "-")
            + (" " + plain[2] if plain[2] else "")
        )
    return ""


def article_license(root):
    for el in root.findall("./front/article-meta/permissions/license"):
        license = open_license(el.get("{http://www.w3.org/1999/xlink}href", ""))
        if license:
            return license
        for child in el.iter():
            for v in [child.get("{http://www.w3.org/1999/xlink}href", ""), child.text]:
                license = open_license(v)
                if license:
                    return license
    return ""


def norm(s):
    return re.sub("[^a-z0-9]+", " ", clean(s).lower()).strip()


def observation(
    db, paper, subject, attribute, value, source, locator, license, metric=None
):
    subject = clean(subject)
    value = clean(value)
    if (
        not subject
        or not value
        or len(subject) > 155
        or len(value) > 240
        or "@" in subject + value
    ):
        return 0
    return db.put(
        "observations",
        id=key(paper, source, locator, subject, attribute, value),
        paper=paper,
        subject=subject,
        attribute=attribute,
        value=value,
        source=source,
        locator=locator,
        license=license,
        **({"metric": metric} if metric else {}),
    )


def table(db, paper, rows, source, locator, license):
    mapping = {}
    identity = None
    written = 0
    depth_header = ""
    geographic_table = False
    for pos, row in enumerate(rows, 1):
        if pos > MAX_ROWS:
            raise ValueError("Metadata table too long")
        if identity is None:
            headers = [norm(x) for x in row]
            geographic_table |= any(
                "geograph" in h or "sampling location" in h for h in headers
            )
            # Pick the first subject column by preference and the first depth
            # column only. Further depth columns may describe parents, not the proband.
            if ("position" in headers or "pos" in headers) and any(
                h in headers for h in ("ref", "alt", "chromosome", "chr")
            ):
                break
            for attr, words in FIELDS.items():
                for word in words:
                    if word in headers:
                        col = headers.index(word)
                        if attr == "depth" and "%" in str(row[col]):
                            continue
                        mapping[attr] = col
                        break
            if "collection locality" not in mapping and (
                geographic_table or {"latitude", "longitude"} <= mapping.keys()
            ):
                for name in ("origin", "state"):
                    if name in headers:
                        mapping["collection locality"] = headers.index(name)
                        break
            if "depth" in mapping:
                depth_header = clean(row[mapping["depth"]])
            if "sample" not in mapping and "depth" in mapping and "id" in headers:
                mapping["sample"] = headers.index("id")
            identity = mapping.get("sample")
            if identity is None or len(mapping) < 2:
                identity = None
                mapping = {}
                if pos >= 16:
                    break
            continue
        if len(row) <= identity:
            continue
        subject = clean(row[identity])
        if (
            not subject
            or subject.lower()
            in (
                "na",
                "n/a",
                "unknown",
                "sample",
                "mean",
                "median",
                "average",
                "total",
                "overall",
                "sd",
                "min",
                "max",
            )
            or len(subject) > 155
        ):
            continue
        for attr, i in mapping.items():
            if (
                attr == "sample"
                or i >= len(row)
                or clean(row[i]).lower() in ("", "na", "n/a", "unknown", ".")
            ):
                continue
            if attr == "depth" and not re.fullmatch(
                r"(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)\s*[x×]?", clean(row[i]), re.I
            ):
                continue
            written += observation(
                db,
                paper,
                subject,
                attr,
                row[i],
                source,
                f"{locator}:row {pos}:col {i + 1}",
                license,
                depth_header if attr == "depth" else None,
            )
    return written


def permitted_zip(data):
    z = zipfile.ZipFile(io.BytesIO(data))
    members = z.infolist()
    if len(members) > 1800 or sum(m.file_size for m in members) > 96_000_000:
        raise ValueError("Archive exceeds extraction limits")
    return z


def spreadsheet(db, paper, data, name, source, locator, license):
    with db.reconcile("observations", paper, source, locator):
        return _spreadsheet(db, paper, data, name, source, locator, license)


def _spreadsheet(db, paper, data, name, source, locator, license):
    if not open_license(license):
        return 0
    db.put(
        "documents",
        id=key(paper, source, locator),
        paper=paper,
        source=source,
        kind="supplement: " + name,
        license=license,
        sha256=hashlib.sha256(data).hexdigest(),
    )
    if name.lower().endswith((".tsv", ".csv", ".txt")):
        try:
            s = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            s = data.decode("cp1252")
        delim = "\t" if "\t" in s[:6000] else ","
        return table(
            db,
            paper,
            csv.reader(io.StringIO(s), delimiter=delim),
            source,
            locator,
            license,
        )
    if not name.lower().endswith(".xlsx"):
        return 0
    from posixpath import normpath

    with permitted_zip(data) as z:
        ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
        ss = (
            [text(s) for s in xml(z.read("xl/sharedStrings.xml"))]
            if "xl/sharedStrings.xml" in z.namelist()
            else []
        )
        targets = {
            x.get("Id"): x.get("Target")
            for x in xml(z.read("xl/_rels/workbook.xml.rels"))
        }
        count = 0
        for sheet in xml(z.read("xl/workbook.xml")).iter(ns + "sheet"):
            target = targets[
                sheet.get(
                    "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
                )
            ]
            path = (
                normpath("xl/" + target) if not target.startswith("/") else target[1:]
            )
            if not path.startswith("xl/worksheets/"):
                continue

            def values():
                rowno = 0
                for r in xml(z.read(path)).iter(ns + "row"):
                    pos = int(r.get("r", rowno + 1))
                    if pos > MAX_ROWS:
                        raise ValueError("Sheet exceeds row limit")
                    while rowno + 1 < pos:
                        rowno += 1
                        yield []
                    rowno = pos
                    a = []
                    for c in r.findall(ns + "c"):
                        col = 0
                        for l in re.match(r"[A-Z]+", c.get("r", "A")).group():
                            col = 26 * col + ord(l) - 64
                        if col > 512:
                            continue
                        a.extend([""] * max(0, col - len(a)))
                        val = c.findtext(ns + "v", "")
                        a[col - 1] = (
                            ss[int(val)]
                            if c.get("t") == "s" and val
                            else text(c.find(ns + "is"))
                            if c.get("t") == "inlineStr"
                            else val
                        )
                    yield a

            count += table(
                db, paper, values(), source, locator + "/" + sheet.get("name"), license
            )
        return count


def parse_jats(db, paper, data, url):
    with db.reconcile("observations", paper, url), db.reconcile("links", paper, url):
        return _parse_jats(db, paper, data, url)


def _parse_jats(db, paper, data, url):
    root = xml(data)
    stored = db.get("papers", paper)
    actual = {
        a.get("pub-id-type"): clean(a.text)
        for a in root.findall("./front/article-meta/article-id")
    }
    if stored and stored["doi"] and actual.get("doi", "").lower() != stored["doi"]:
        raise ValueError("Full text DOI does not match")
    lic = article_license(root)
    if not lic:
        license_nodes = root.findall("./front/article-meta/permissions/license")
        status = (
            "licence outside extraction policy"
            if any(
                "creativecommons.org/" in (text(el) + " " + str(el.attrib)).lower()
                for el in license_nodes
            )
            else "rights unconfirmed"
        )
        db.put("papers", id=paper, fulltext=status)
        return None
    db.put(
        "documents",
        id=key(paper, url),
        paper=paper,
        source=url,
        kind="JATS full text",
        license=lic,
        sha256=hashlib.sha256(data).hexdigest(),
    )
    body = root.find("body")
    if body is None:
        raise ValueError("Full text lacks JATS body")
    for i, para in enumerate(body.iter("p"), 1):
        paragraph = accession_text(para)
        for assembly in set(re.findall(r"\bGC[AF]_\d{9}\.\d+\b", paragraph)):
            observation(
                db,
                paper,
                "assembly mention",
                "assembly accession",
                assembly,
                url,
                f"body/p[{i}]",
                lic,
            )
        for accession in set(
            re.findall(
                r"(?<![A-Za-z0-9])(?:[SED]RR|CRR|SAMN|SAMEA|SAMD|SAMC|ERZ)\d{4,}(?!\d)",
                paragraph,
            )
        ):
            observation(
                db,
                paper,
                accession,
                "accession mentioned",
                accession,
                url,
                f"body/p[{i}]",
                lic,
            )
        for match in re.finditer(
            r"\b(\d[\d,]{0,8})\s+(individuals|offspring|trios|families|breeds|populations|samples)\b",
            paragraph,
            re.I,
        ):
            observation(
                db,
                paper,
                "cohort mention",
                "reported " + match[2].lower(),
                match[1],
                url,
                f"body/p[{i}]",
                lic,
            )
        for match in re.finditer(
            r"(?:depth|coverage)\s+(?:of\s+)?(?:approximately\s+)?(\d+(?:\.\d+)?)\s*[×x]",
            paragraph,
            re.I,
        ):
            observation(
                db,
                paper,
                "cohort mention",
                "reported depth (x)",
                match[1],
                url,
                f"body/p[{i}]",
                lic,
            )
        for acc in set(ACCESSION.findall(paragraph)):
            link(db, paper, acc.upper(), "mentioned in full text", url, f"body/p[{i}]")
    for i, wrap in enumerate(body.iter("table-wrap"), 1):
        # Third-party credits or a separate permission statement require separate clearance.
        if (
            wrap.find(".//permissions") is not None
            or wrap.find(".//attrib") is not None
            or re.search(
                r"variants discovered for (?:three |the )?\w*\s*breeds",
                text(wrap.find("caption")),
                re.I,
            )
        ):
            continue
        rows = (
            [text(c) for c in tr if shorttag(c) in ("th", "td")]
            for tr in wrap.iter("tr")
        )
        table(db, paper, rows, url, wrap.get("id") or f"table {i}", lic)
    availability = ""
    location_found = ""
    for section_type in ("sec", "notes", "custom-meta"):
        for i, sec in enumerate(root.iter(section_type), 1):
            heading = " ".join(
                [
                    text(sec.find("title")),
                    text(sec.find("meta-name")),
                    sec.get("sec-type", ""),
                    sec.get("notes-type", ""),
                ]
            ).replace("-", " ")
            if not re.search(
                r"data(?: and code)? availability|availability of (?:data|supporting data)|data access|data records|accessibility of data|data accessibility|data deposition|sequence accession",
                heading,
                re.I,
            ):
                continue
            statement = accession_text(sec)
            locator = f"{section_type}[{i}]"
            restricted = re.search(
                r"(?:reasonable|upon) request|not publicly available|restrictions apply",
                statement,
                re.I,
            )
            accs = set(ACCESSION.findall(statement))
            if restricted:
                availability, location_found = "access conditions reported", locator
            elif not availability:
                availability, location_found = (
                    "public archive cited" if accs else "statement located",
                    locator,
                )
            for acc in accs:
                link(
                    db, paper, acc.upper(), "data availability statement", url, locator
                )
    db.put(
        "papers",
        id=paper,
        availability=availability,
        availability_location=location_found,
    )
    db.put("papers", id=paper, license=lic, fulltext="open full text processed")
    return root


def supplement_names(root):
    names = set()
    for wrapper in root.iter("supplementary-material"):
        if (
            wrapper.find(".//permissions") is not None
            or wrapper.find(".//attrib") is not None
        ):
            continue
        if re.search(
            r"third.party|all rights reserved|reprinted|reproduced with permission",
            text(wrapper),
            re.I,
        ):
            continue
        for el in wrapper.iter():
            ref = el.get("{http://www.w3.org/1999/xlink}href", "")
            if ref:
                names.add(urlsplit(ref).path.split("/")[-1])
    return sorted(
        n for n in names if n.lower().endswith((".xlsx", ".tsv", ".csv", ".txt"))
    )
