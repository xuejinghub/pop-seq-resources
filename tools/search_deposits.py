"""Find public sequencing deposits and follow their explicit article DOI relations."""

import argparse
import csv
from datetime import date
from hashlib import sha256
import json
from pathlib import Path
from urllib.parse import urlsplit
from harvest.net import Client, address

GROUPS = {
    "mammals": "mammal mammalian ungulate ruminant primate rodent carnivore marsupial cetacean bat cattle sheep goat pig deer wolf bear vole mouse lemur monkey macaque horse buffalo antelope seal whale dolphin elephant carnivora",
    "birds": "avian bird finch passerine sparrow warbler duck goose penguin chicken falcon eagle parrot seabird pigeon songbird flycatcher swallow grouse tern owl",
    "fish_herpetofauna": "fish fishes salmon trout cichlid stickleback cod carp char shark ray eel bass killifish guppy frog toad salamander reptile turtle tortoise lizard gecko snake crocodile",
    "invertebrates": "invertebrate insect butterfly moth beetle bee ant fly Drosophila crustacean shrimp crab oyster mussel scallop snail abalone coral cnidarian urchin lancelet amphioxus tunicate nematode annelid earthworm",
    "plants": "plant crop cultivar landrace germplasm wildflower tree forest fern conifer pine oak poplar aspen spruce birch maple eucalyptus willow orchid rice wheat maize barley millet rye oat sorghum soybean pea lentil sunflower cotton tomato potato grape apple peach pear citrus cucumber melon watermelon pumpkin strawberry cassava banana palm Arabidopsis Brassica",
}
METHODS = 'resequenc* OR "population genomics" OR "whole genome sequencing" OR "whole-genome sequences" OR "whole genomes" OR "genome-wide variation" OR "genomic diversity" OR (pedigree AND genome*) OR (trios AND genome*)'
ARTICLE_RELATIONS = {
    "IsSupplementTo",
    "IsDescribedBy",
    "IsPublishedIn",
    "IsReferencedBy",
    "IsCitedBy",
}


def fields(terms):
    return f"(titles.title:({terms}) OR descriptions.description:({terms}))"


def query(group, end_year):
    taxa = " OR ".join(GROUPS[group].split())
    return f"types.resourceTypeGeneral:Dataset AND publicationYear:[2005 TO {end_year}] AND {fields(METHODS)} AND {fields(taxa)}"


def collect(client, url, cache):
    seen = set()
    while url:
        host = urlsplit(url)
        if url in seen or host.scheme != "https" or host.hostname != "api.datacite.org":
            raise ValueError("Unexpected or repeated DataCite cursor")
        seen.add(url)
        file = cache / (sha256(url.encode()).hexdigest() + ".json")
        if file.exists():
            page = json.loads(file.read_bytes())
        else:
            page = client.json(url)
            if not isinstance(page.get("data"), list):
                raise ValueError("Invalid DataCite result")
            file.write_text(json.dumps(page, ensure_ascii=False))
        yield page
        url = page.get("links", {}).get("next")


def relations(attributes):
    return sorted(
        {
            str(r["relatedIdentifier"]).strip().lower()
            for r in attributes.get("relatedIdentifiers", [])
            if r.get("relatedIdentifierType") == "DOI"
            and r.get("relationType") in ARTICLE_RELATIONS
            and str(r.get("relatedIdentifier", "")).lower().startswith("10.")
        }
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--end-year", type=int, required=True)
    p.add_argument("--cache", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    a.cache.mkdir(parents=True, exist_ok=True)
    client = Client()
    found = {}
    queries = {}
    for group in GROUPS:
        term = query(group, a.end_year)
        url = address(
            "https://api.datacite.org/dois",
            query=term,
            **{
                "page[cursor]": "1",
                "page[size]": 100,
                "fields[dois]": "doi,titles,publicationYear,relatedIdentifiers,url,publisher",
            },
        )
        ids = set()
        pages = 0
        total = None
        for page in collect(client, url, a.cache):
            pages += 1
            if total is None:
                total = page["meta"]["total"]
            for item in page["data"]:
                v = item["attributes"]
                doi = item["id"].lower()
                ids.add(doi)
                row = found.setdefault(
                    doi,
                    dict(
                        deposit_doi=doi,
                        title=v["titles"][0]["title"],
                        year=v.get("publicationYear", ""),
                        article_relation_candidates=" | ".join(relations(v)),
                        groups=[],
                    ),
                )
                if group not in row["groups"]:
                    row["groups"].append(group)
        if len(ids) != total:
            raise ValueError(
                f"Incomplete or changing DataCite result in {group}: {len(ids)} of {total}"
            )
        queries[group] = dict(query=term, pages=pages, unique_dois=len(ids))
        print(group, len(ids), flush=True)
    a.output.mkdir(parents=True, exist_ok=True)
    with (a.cache / "deposit-candidates.tsv").open("w") as f:
        w = csv.DictWriter(
            f,
            fieldnames=[
                "deposit_doi",
                "title",
                "year",
                "article_relation_candidates",
                "groups",
            ],
            delimiter="\t",
            lineterminator="\n",
        )
        w.writeheader()
        for k in sorted(found):
            row = found[k]
            w.writerow({**row, "groups": "|".join(row["groups"])})
    r = {
        "provider": "DataCite",
        "retrieved": str(date.today()),
        "year_from": 2005,
        "year_to": a.end_year,
        "unique_deposit_dois": len(found),
        "with_relation_candidates": sum(
            bool(r["article_relation_candidates"]) for r in found.values()
        ),
        "queries": queries,
        "relation_types": sorted(ARTICLE_RELATIONS),
    }
    (a.output / "deposit-search.json").write_text(
        json.dumps(r, ensure_ascii=False, indent=2) + "\n"
    )


if __name__ == "__main__":
    main()
