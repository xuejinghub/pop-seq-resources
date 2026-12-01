"""Evidence-backed sampling locations and parent–offspring diagrams for study pages."""

import csv
from collections import Counter, defaultdict
from html import escape
import json
import math
import re

from .store import key, accession_url

EMPTY = {
    "",
    "-",
    "--",
    "0",
    "-9",
    "n/a",
    "na",
    "nan",
    "none",
    "null",
    "unknown",
    "not applicable",
    "not available",
    "not collected",
    "not provided",
    "missing",
    "_no_info",
    "no information",
    "not determined",
    "unreported",
    "unspecified",
    "restricted access",
    "fathered in the wild",
    "?",
    "not known",
    "not sequenced",
    "not reported",
}


def label(value):
    s = " ".join(str(value or "").split())
    return "" if s.casefold() in EMPTY or s.casefold().startswith("missing:") else s


def point(lat, lon):
    try:
        x, y = float(lat), float(lon)
    except (TypeError, ValueError):
        return None
    if math.isfinite(x) and math.isfinite(y) and -90 <= x <= 90 and -180 <= y <= 180:
        return (x, y)
    return None


def save_places(db, project, rows, url=""):
    """Reconcile complete ENA WGS sample metadata, de-duplicating technical runs."""
    if not rows:
        if "country" in url or "location" in url:
            db.db.execute("delete from sampling_places where project=?", (project,))
        return
    if not any(k in rows[0] for k in ("country", "location", "lat", "lon")):
        return
    values = defaultdict(lambda: (set(), set()))
    for row in rows:
        if (
            row.get("study_accession") != project
            and row.get("secondary_study_accession") != project
        ):
            continue
        sample = row.get("sample_accession", "")
        if row.get("library_strategy") != "WGS" or not re.fullmatch(
            r"SAM(?:N|EA|D|C)\d+", sample
        ):
            continue
        loc = label(row.get("country")) or label(row.get("location"))
        ll = point(row.get("lat"), row.get("lon"))
        if loc:
            values[sample][0].add(loc)
        if ll:
            values[sample][1].add(ll)
    if not db.get("projects", project) and values:
        db.put("projects", id=project, url=accession_url(project), origin="ENA")
    keep = set()
    for sample, (locs, points) in values.items():
        loc = next(iter(locs)) if len(locs) == 1 else ""
        ll = next(iter(points)) if len(points) == 1 else None
        if not loc and ll is None:
            continue
        uid = key(project, sample)
        db.put(
            "sampling_places",
            id=uid,
            project=project,
            sample=sample,
            locality=loc,
            latitude=ll[0] if ll else None,
            longitude=ll[1] if ll else None,
        )
        keep.add(uid)
    db.db.executemany(
        "delete from sampling_places where id=?",
        [
            (r[0],)
            for r in db.db.execute(
                "select id from sampling_places where project=?", (project,)
            )
            if r[0] not in keep
        ],
    )


def summarize_places(rows):
    groups = Counter((r["locality"] or "", r["latitude"], r["longitude"]) for r in rows)
    return [
        {"name": name, "lat": lat, "lon": lon, "n": n}
        for (name, lat, lon), n in sorted(
            groups.items(), key=lambda x: (-x[1], str(x[0]))
        )
    ]


def collection_context(db, root):
    """Index once per render; source tables remain separate when subjects may overlap."""
    archive = defaultdict(list)
    for r in db.db.execute(
        "select project,locality,latitude,longitude from sampling_places order by project,sample"
    ):
        archive[r["project"]].append(r)
    sources = {
        r[0]: r[1] for r in db.db.execute("select id,source from archive_census")
    }
    tables = defaultdict(
        lambda: defaultdict(lambda: defaultdict(lambda: defaultdict(set)))
    )
    sql = """select paper,source,locator,subject,attribute,value from observations
           where attribute in ('sire','dam','family','collection locality','latitude','longitude') order by paper,source,locator"""
    for r in db.db.execute(sql):
        if ":row " not in r["locator"]:
            continue
        table = r["locator"].rsplit(":row ", 1)[0]
        val = label(r["value"])
        subject = label(r["subject"])
        if r["attribute"] in ("latitude", "longitude"):
            val = str(r["value"]).strip() if r["value"] is not None else ""
        if val and subject:
            tables[(r["paper"], r["source"], table)][subject][
                r["locator"].rsplit(":col ", 1)[0]
            ][r["attribute"]].add(val)
    geos = defaultdict(list)
    families = defaultdict(list)
    for (paper, url, table), subjects in tables.items():
        places = []
        pairs = defaultdict(list)
        for subject, observed_rows in subjects.items():
            attrs = defaultdict(set)
            points = set()
            reported_pairs = set()
            for fields in observed_rows.values():
                for k, values in fields.items():
                    attrs[k].update(values)

                def single(k):
                    values = fields.get(k, set())
                    return next(iter(values)) if len(values) == 1 else ""

                ll = point(single("latitude"), single("longitude"))
                if ll:
                    points.add(ll)
                if single("sire") or single("dam"):
                    reported_pairs.add((single("sire"), single("dam")))
            loc = (
                next(iter(attrs["collection locality"]))
                if len(attrs["collection locality"]) == 1
                else ""
            )
            ll = next(iter(points)) if len(points) == 1 else None
            if loc or ll:
                places.append(
                    dict(
                        locality=loc,
                        latitude=ll[0] if ll else None,
                        longitude=ll[1] if ll else None,
                    )
                )
            if (
                len(attrs["sire"]) > 1
                or len(attrs["dam"]) > 1
                or len(attrs["family"]) > 1
            ):
                continue
            complete = [p for p in reported_pairs if all(p)]
            selected = complete or list(reported_pairs)
            if len(selected) == 1 and subject not in selected[0]:
                pairs[(next(iter(attrs["family"]), ""), *selected[0])].append(subject)
        if places:
            geos[paper].append(
                dict(source=url, table=table, places=summarize_places(places))
            )
        for (family, sire, dam), children in sorted(pairs.items()):
            families[paper].append(
                dict(
                    family=family,
                    sire=sire,
                    dam=dam,
                    children=sorted(children),
                    source=url,
                    table=table,
                )
            )
    archive_parents = defaultdict(set)
    for row in db.db.execute(
        "select project,sample,relation,target,source from sample_relations"
    ):
        typ = row["relation"].strip().casefold().replace("_", " ").replace("-", " ")
        if typ in ("parent of", "is parent of", "is a parent of"):
            parent, child = row["sample"], row["target"]
        elif typ in ("child of", "is child of", "is a child of", "has parent"):
            child, parent = row["sample"], row["target"]
        else:
            continue
        if child != parent:
            archive_parents[(row["project"], child)].add((parent, row["source"]))
    archive_families = defaultdict(list)
    for (project, child), relations in sorted(archive_parents.items()):
        parents = sorted({p for p, source in relations})
        if len(parents) <= 2:
            archive_families[project].append(
                dict(
                    family=child,
                    sire="",
                    dam="",
                    parents=parents,
                    children=[child],
                    source=sorted({url for _, url in relations})[0],
                    table="BioSamples relationships",
                    evidence_urls=sorted({url for _, url in relations}),
                )
            )
    curated = root / "data/pedigree-links.tsv"
    if curated.is_file():
        verified = defaultdict(set)
        with curated.open(encoding="utf-8-sig") as f:
            for row in csv.DictReader(f, delimiter="\t"):
                parents = (label(row["sire"]), label(row["dam"]))
                child = label(row["offspring"])
                if child and any(parents) and child not in parents:
                    verified[
                        (
                            row["dataset_id"],
                            row["family"],
                            *parents,
                            row["source"],
                            row["locator"],
                        )
                    ].add(child)
        for (project, family, sire, dam, source, table), children in sorted(
            verified.items()
        ):
            archive_families[project].append(
                dict(
                    family=family,
                    sire=sire,
                    dam=dam,
                    source=source,
                    table=table,
                    children=sorted(children),
                )
            )
    designs = root / "data/pedigree-designs.json"
    return (
        archive,
        sources,
        geos,
        families,
        archive_families,
        json.loads(designs.read_bytes()) if designs.exists() else {},
    )


def study_context(index, r, primary_articles):
    archive, sources, geos, families, archive_families, designs = index
    geography = []
    if r["id"] in archive:
        geography.append(
            dict(
                source=sources.get(r["id"]) or accession_url(r["id"]),
                table="ENA · BioSample",
                places=summarize_places(archive[r["id"]]),
            )
        )
    kin = list(archive_families.get(r["id"], []))
    for pid in sorted(primary_articles):
        geography.extend(geos.get(pid, []))
        kin.extend(families.get(pid, []))
    return dict(
        geography=geography,
        pedigree=kin if "家系" in r["design"] else [],
        design=designs.get(r["id"]) if "家系" in r["design"] else None,
    )


def section(ed, r):
    data = r.get("context", {})
    if not (data.get("pedigree") or data.get("design")):
        return ""
    t = ed.t
    en = ed.en
    e = lambda s: escape(str(s), quote=True)
    prefix = "../" if en else "../../"
    result = ""
    families = data.get("pedigree", [])
    design = data.get("design")
    if families or design:
        result += (
            '<section class="cohort-panel" id="pedigree"><h2>'
            + t("Pedigree structure", "家系结构")
            + "</h2>"
        )
        if design:
            nodes = design["nodes_en" if en else "nodes_zh"]
            result += (
                "<h3>"
                + t("Study design", "论文报告的家系设计")
                + '</h3><div class="ped-design">'
                + '<span class="ped-step">↓</span>'.join(
                    "<span>" + e(k) + "</span>" for k in nodes
                )
                + "</div><p>"
                + e(design["note_en" if en else "note_zh"])
                + ' · <a href="'
                + e(design["source"])
                + '">'
                + e(design["locator"])
                + " ↗</a></p>"
            )
        if families:
            opts = "".join(
                f'<option value="{i}">{e(v["family"] or str(i + 1))} · {e(" + ".join(v.get("parents", [])) or v["sire"] or "?")} × {e(v["dam"] or "?")} ({len(v["children"])})</option>'
                for i, v in enumerate(families)
            )
            defaults = families[0]
            sdata = json.dumps(
                families, ensure_ascii=False, separators=(",", ":")
            ).replace("<", "\\u003c")
            result += f'<div class="ped-view" data-lang="{ed.lang}"><h3>{t("Reported parent–offspring links", "来源记录的亲子关系")}</h3><label>{t("Parental group", "选择亲本组")} <select>{opts}</select></label><div class="ped-parents"></div><div class="ped-line">↓</div><div class="ped-children"></div><p class="ped-cite"></p><script type="application/json">{sdata}</script><noscript>{e(" + ".join(defaults.get("parents", [])) or defaults["sire"] or "?")} × {e(defaults["dam"] or "?")} → {e(", ".join(defaults["children"]))}</noscript></div>'
        result += "</section>"
    return (
        '<div class="frame cohort-context">'
        + result
        + "</div>"
        + f'<script src="{prefix}assets/study-context.js" defer></script>'
    )
