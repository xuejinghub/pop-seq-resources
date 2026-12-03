"""Build the integrated sampling and species pages using the site's catalogue and a pinned reference tree."""

import csv
import json
import math
import re
from collections import defaultdict
from urllib.parse import urlsplit

from .store import key

ROUTES = {
    "sampling.html": ("map", "Sampling atlas", "样点地图"),
    "species-tree.html": ("tree", "Species tree", "物种树"),
}


def taxon_names(value):
    """Match named species/genera conservatively; never split hybrids into individuals."""
    genus = ""
    for token in re.split(
        r"\s*(?:[;,·/]|\band\b)\s*", re.sub(r"\([^()]*\)", "", value)
    ):
        token = re.sub(r"^(?:wild |domestic |related )", "", token.strip())
        if not token or re.search(r"\s[xX×]\s|×", token):
            continue
        short = re.match(r"^([A-Z])\.\s+([a-z][a-z-]+)", token)
        if short and genus.startswith(short[1]):
            token = genus + " " + token[short.start(2) :]
        match = re.match(r"^([A-Z][a-z]{2,})(?:\s+([a-z][a-z-]+))?", token)
        if not match:
            continue
        genus, epithet = match.groups()
        if genus in {
            "Vertebrata",
            "Lake",
            "Ethiopian",
            "Chinese",
            "European",
            "African",
        }:
            continue
        if epithet in {
            "spp",
            "sp",
            "and",
            "with",
            "including",
            "species",
            "related",
            "various",
            "hybrids",
            "complex",
        } or re.search(r"\bcomplex\b", token):
            epithet = None
        if epithet is None and not match[2] and token != genus:
            continue
        name = f"{genus} {epithet}" if epithet else genus
        if genus != "Homo":
            yield name, "species" if epithet else "genus"


def read_table(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream, delimiter="\t"))


def url(value):
    return (
        value
        if urlsplit(value).scheme in {"http", "https", "ftp"}
        and urlsplit(value).hostname
        else ""
    )


def coordinate(raw, limit):
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) and abs(value) <= limit else None


def build_data(root):
    data = root / "data"
    ref = json.loads((data / "explorer/reference.json").read_bytes())
    mapping = {
        (name, rank, group): (ott, canonical)
        for name, rank, group, ott, canonical in ref["bindings"]
    }
    nodes = {ott: dict(node, a={}) for ott, node in ref["nodes"].items()}
    pending = defaultdict(dict)
    studies, locations, sources, source_index = [], [], [], {}
    en, zh = (
        {r["id"]: r for r in read_table(data / fn)}
        for fn in ("catalog.tsv", "catalog.zh.tsv")
    )
    for si, row in enumerate(json.loads((data / "datasets/index.json").read_bytes())):
        sid = row["id"]
        e, z = en[sid], zh[sid]
        studies.append(
            dict(
                id=sid,
                t=e["title"],
                z=z["title"],
                c=e["common"],
                cz=z["common"],
                sp=row["species"],
                g=e["group"],
                gz=z["group"],
                n=row["count"],
                u=row["unit"],
                uz=z["unit"],
                doi=row["articles"],
                url=url(row["archive_url"]),
                depth=e["depth"],
                depthZh=z["depth"],
                reference=e["reference"],
                refZh=z["reference"],
                vcf=e["vcf"] == "Public VCF",
                ped="家系" in row["design"],
                pop="群体" in row["design"],
            )
        )
        for role, names in (
            (1, [row["species"]]),
            (2, row.get("archive_species_counts", {})),
        ):
            for label in names:
                for name, rank in taxon_names(label):
                    ott, canonical = mapping.get((name, rank, e["group"]), (None, name))
                    if ott in nodes:
                        matches = nodes[ott]["a"]
                    elif ott:
                        matches = pending[(canonical, "unplaced")]
                    elif name.split()[-1] not in {
                        "aff",
                        "relatives",
                        "founders",
                        "hybrid",
                        "Asteraceae",
                    }:
                        matches = pending[(name, "unmatched")]
                    else:
                        continue
                    matches[si] = min(matches.get(si, role), role)
        file = data / "datasets/context" / (key("dataset", sid)[:24] + "-geography.tsv")
        if file.is_file():
            for record in read_table(file):
                source = (url(record["source"]), record["table"])
                if source not in source_index:
                    source_index[source] = len(sources)
                    sources.append(source)
                locations.append(
                    [
                        si,
                        source_index[source],
                        record["locality"],
                        coordinate(record["latitude"], 90),
                        coordinate(record["longitude"], 180),
                        int(record["count"]),
                    ]
                )
    placed = {i for node in nodes.values() for i in node["a"]}
    articles = {
        r["doi"]: r["title"] or r["doi"]
        for r in read_table(data / "datasets/articles.tsv")
        if r["doi"]
    }
    return dict(
        studies=studies,
        locs=locations,
        sources=sources,
        nodes=nodes,
        root=ref["root"],
        pending=[
            dict(name=n, reason=reason, a=a)
            for (n, reason), a in sorted(pending.items())
        ],
        noTree=sorted(set(range(len(studies))) - placed),
        land=json.loads((data / "explorer/land.json").read_bytes()),
        newick=ref["newick"],
        version=ref["version"],
        ott=ref["ott"],
        articles=articles,
    )


def render_explorers(root):
    from build import Edition, write

    if not (root / "data/explorer/reference.json").is_file():
        return
    model = json.dumps(build_data(root), ensure_ascii=False, separators=(",", ":"))
    # A local script bundle works with both file:// and Pages, without a fetch request.
    write(
        root / "data/datasets/explorer-data.js",
        "window.PopSeqExplorerData="
        + model.replace("<", "\\u003c")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
        + ";\n",
    )
    template = (root / "tools/explorer-panels.html").read_text(encoding="utf8")
    for lang in ("en", "zh"):
        ed = Edition(lang, [], [], root=root)
        for path, (view, en, zh) in ROUTES.items():
            body = (
                template.replace("@@VIEW@@", view)
                .replace("@@MAP_HIDDEN@@", "hidden" if view == "tree" else "")
                .replace("@@TREE_HIDDEN@@", "hidden" if view == "map" else "")
            )
            ed.shell(
                path,
                ed.t(en, zh),
                body,
                section=path,
                styles=("explorer.css",),
                scripts=("data/datasets/explorer-data.js", "assets/explorer.js"),
            )
