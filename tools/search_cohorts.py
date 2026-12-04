"""Enumerate reproducible title/abstract and title-control PubMed screening sets."""

import argparse
import csv
from datetime import date, timedelta
from hashlib import sha256
import json
from pathlib import Path
import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
SEQUENCING = [
    "whole genome sequencing",
    "whole genome resequencing",
    "whole genome sequences",
    "whole genomes",
    "genome resequencing",
    "resequencing",
    "re-sequencing",
    "population genomic*",
    "population sequencing",
    "whole genome sequenced",
    "deep sequencing",
    "WGS",
]
DESIGN = [
    "population*",
    "breed*",
    "germplasm",
    "landrace*",
    "accession*",
    "inbred",
    "genetic diversity",
    "genomic diversity",
    "haplotype*",
    "domestication",
    "local adaptation",
    "gene flow",
    "pedigree*",
    "trio*",
    "offspring",
    "parent progeny",
    "segregating",
    "families",
    "natural variation",
    "ecotype*",
]
FAMILY = [
    "pedigree*",
    "parent offspring",
    "parent progeny",
    "trio*",
    "offspring",
    "recombinant inbred",
    "controlled cross*",
    "nuclear famil*",
    "full sib*",
    "half sib*",
    "mapping famil*",
    "mapping cross*",
    "F2 cross*",
    "intercross*",
    "three generation pedigree*",
]
INHERITANCE = [
    "de novo mutation*",
    "germline mutation*",
    "recombination",
    "genome sequenc*",
    "mutation rate*",
    "crossover*",
    "linkage map*",
    "meiotic cross*",
]
GROUPS = {
    "mammals": (
        [
            "Artiodactyla",
            "Carnivora",
            "Rodentia",
            "Chiroptera",
            "Cetacea",
            "Perissodactyla",
            "Marsupialia",
            "Lemuridae",
            "Cercopithecidae",
        ],
        [
            "cattle",
            "bovine",
            "goat*",
            "sheep",
            "pig",
            "pigs",
            "dog",
            "dogs",
            "canid*",
            "horse*",
            "deer",
            "wolf",
            "wolves",
            "yak",
            "mice",
            "vole*",
            "bat",
            "bats",
            "primate*",
            "lemur*",
            "macaque*",
            "cetacean*",
            "panda*",
            "rabbit*",
            "camel*",
            "alpaca*",
            "bison",
            "buffalo",
            "elephant*",
        ],
    ),
    "birds": (
        ["Birds"],
        [
            "bird*",
            "avian",
            "chicken*",
            "duck*",
            "goose",
            "geese",
            "owl*",
            "finch*",
            "penguin*",
            "sparrow*",
            "flycatcher*",
            "gallus",
            "warbler*",
        ],
    ),
    "fish_amphibians_reptiles": (
        ["Fishes", "Amphibians", "Reptiles"],
        [
            "fish*",
            "salmon*",
            "trout",
            "stickleback*",
            "cichlid*",
            "carp",
            "cod",
            "shark*",
            "frog*",
            "lizard*",
            "turtle*",
            "snake*",
            "amphibian*",
            "reptile*",
        ],
    ),
    "invertebrates": (
        [
            "Arthropods",
            "Mollusca",
            "Echinodermata",
            "Cnidaria",
            "Urochordata",
            "Cephalochordata",
            "Nematoda",
        ],
        [
            "drosophila",
            "butterfl*",
            "bee",
            "bees",
            "honeybee*",
            "silkworm*",
            "beetle*",
            "oyster*",
            "mollusc*",
            "coral*",
            "urchin*",
            "amphioxus",
            "tunicate*",
            "caenorhabditis",
            "shrimp*",
            "crab*",
        ],
    ),
    "plants": (
        ["Viridiplantae", "Plants"],
        [
            "plant*",
            "crop*",
            "germplasm",
            "landrace*",
            "arabidopsis",
            "capsella",
            "brachypodium",
            "rice",
            "wheat",
            "barley",
            "maize",
            "soybean*",
            "sorghum",
            "chickpea*",
            "cotton",
            "grape*",
            "tomato*",
            "cucumber*",
            "sunflower*",
            "poplar*",
            "spruce*",
            "oak",
            "oaks",
            "peach",
            "brassica",
            "millet*",
            "cassava",
            "apple*",
            "potato*",
            "rapeseed",
            "orchid*",
            "moss*",
            "fern*",
        ],
    ),
}


def terms(words, field):
    return "(" + " OR ".join('"' + s + '"[' + field + "]" for s in words) + ")"


def make_query(group, field):
    mesh, names = GROUPS[group]
    tax = "(" + terms(mesh, "mh") + " OR " + terms(names, "tiab") + ")"
    concept = (
        "(("
        + terms(SEQUENCING, field)
        + " AND "
        + terms(DESIGN, field)
        + ") OR ("
        + terms(FAMILY, field)
        + " AND "
        + terms(INHERITANCE, field)
        + "))"
    )
    return (
        tax
        + " AND "
        + concept
        + " NOT (Humans[mh] NOT Animals[mh:noexp]) NOT (Review[pt] OR Editorial[pt] OR Comment[pt])"
    )


def fetch(term, a, b, cache):
    q = term + ' AND ("' + a.isoformat() + '"[dp] : "' + b.isoformat() + '"[dp])'
    params = {
        "db": "pubmed",
        "term": q,
        "retmax": 9999,
        "retmode": "json",
        "tool": "popseqatlas",
    }
    f = cache / (sha256(q.encode()).hexdigest() + ".json")
    if f.exists():
        return json.loads(f.read_bytes())
    url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?" + urlencode(
        params
    )
    for attempt in range(3):
        try:
            with urlopen(
                Request(url, headers={"User-Agent": "PopSeqAtlas/1.1"}), timeout=30
            ) as res:
                raw = res.read(1_000_001)
            if len(raw) > 1_000_000:
                raise ValueError("oversize PMID response")
            d = json.loads(raw)["esearchresult"]
            if "count" not in d or d.get("ERROR"):
                raise ValueError("invalid ESearch response")
            break
        except (OSError, ValueError, KeyError):
            if attempt == 2:
                raise
            time.sleep(1 + attempt * 2)
    f.write_text(json.dumps(d))
    time.sleep(0.4)
    return d


def enumerate_ids(term, a, b, cache, audit):
    data = fetch(term, a, b, cache)
    n = int(data["count"])
    ids = data["idlist"]
    audit.append(
        {
            "from": str(a),
            "to": str(b),
            "reported": n,
            "warnings": data.get("warninglist", {}),
            "errors": data.get("errorlist", {}),
        }
    )
    if n >= 9999:
        if a == b:
            raise ValueError("Single day exceeds PubMed ESearch capacity")
        mid = a + (b - a) // 2
        return enumerate_ids(term, a, mid, cache, audit) | enumerate_ids(
            term, mid + timedelta(days=1), b, cache, audit
        )
    if len(set(ids)) != n:
        raise ValueError("Incomplete PubMed ID set")
    return set(ids)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--start", type=date.fromisoformat, default=date(2005, 1, 1))
    p.add_argument("--end", type=date.fromisoformat, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--cache", type=Path, required=True)
    args = p.parse_args()
    args.cache.mkdir(parents=True, exist_ok=True)
    groups = {}
    control = {}
    queries = {}
    for g in GROUPS:
        queries[g] = {}
        for f in ["tiab", "ti"]:
            term = make_query(g, f)
            audit = []
            ids = enumerate_ids(term, args.start, args.end, args.cache, audit)
            (groups if f == "tiab" else control)[g] = ids
            queries[g][f] = {
                "term": term,
                "partitions": audit,
                "unique_pmids": len(ids),
            }
            print(g, f, len(ids), flush=True)
    all_ids = set.union(*groups.values())
    title_ids = set.union(*control.values())
    args.output.mkdir(parents=True, exist_ok=True)
    with (args.output / "candidates.tsv").open("w") as out:
        w = csv.writer(out, delimiter="\t", lineterminator="\n")
        w.writerow(["pmid", "query_groups", "title_control_groups"])
        for i in sorted(all_ids, key=int):
            w.writerow(
                [
                    i,
                    "|".join(g for g in groups if i in groups[g]),
                    "|".join(g for g in control if i in control[g]),
                ]
            )
    summary = {
        "provider": "PubMed ESearch",
        "publication_from": str(args.start),
        "publication_to": str(args.end),
        "retrieved": str(date.today()),
        "unique_tiab": len(all_ids),
        "unique_title_control": len(title_ids),
        "additional_tiab_pmids": len(all_ids - title_ids),
        "queries": queries,
    }
    (args.output / "search.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n"
    )


if __name__ == "__main__":
    main()
