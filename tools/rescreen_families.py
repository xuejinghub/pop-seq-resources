"""Replay the daily family-design screen against an enumerated PubMed snapshot."""
import argparse
import csv
from datetime import datetime, timezone
import fcntl
import hashlib
import json
from pathlib import Path

from harvest.directory import genus_groups, reviews, rows_tsv
from harvest.ingest import paper
from harvest.net import Client
from harvest.publish import render
from harvest.runner import events
from harvest.sources import WHOLE_GENOME, family_candidate, pubmed_records
from harvest.store import Store, atomic, seed
from metadata_agent import report

ROOT = Path(__file__).resolve().parents[1]


def batches(ids, cache, client):
    cache.mkdir(parents=True, exist_ok=True)
    for start in range(0, len(ids), 120):
        batch = ids[start:start + 120]
        digest = hashlib.sha256(",".join(batch).encode()).hexdigest()
        path = cache / (digest + ".json")
        if path.exists():
            items = json.loads(path.read_bytes())
        else:
            items = pubmed_records(client, batch)
        returned = {r["pmid"] for r in items}
        for missing in sorted(set(batch) - returned):
            items.extend(pubmed_records(client, [missing]))
        found = [v["pmid"] for v in items]
        if len(set(found)) != len(found) or not set(found).issubset(batch):
            raise ValueError("Duplicate or unexpected PubMed IDs in response")
        if not path.exists() or set(found) != returned:
            atomic(path, json.dumps(items, ensure_ascii=False).encode())
        yield items, sorted(set(batch) - set(found))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True)
    args = parser.parse_args()
    src = ROOT / "data/search"
    with (src / "candidates.tsv").open(encoding="utf-8-sig") as f:
        ids = [r["pmid"] for r in csv.DictReader(f, delimiter="\t")]
    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate candidate PMID")
    cfg = json.loads((ROOT / "tools/harvest/config.json").read_bytes())
    cfg["taxon_terms"] = sorted(set(cfg["taxon_terms"]) | set(genus_groups(reviews(ROOT).values())))
    hits, missing, with_abstract = [], [], 0
    for items, unavailable in batches(ids, args.cache, Client()):
        missing.extend(unavailable)
        for item in items:
            with_abstract += bool(item.get("summary"))
            if family_candidate(item, cfg) and item.get("kind") != "retracted publication":
                hits.append(item)
    runtime = ROOT / "tmp/metadata-agent"
    runtime.mkdir(parents=True, exist_ok=True)
    day = str(datetime.now(timezone.utc).date())
    with (runtime / "writer.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        db = Store(ROOT / "data/registry")
        seed(db, ROOT)
        db.db.commit()
        events(db, day)
        rows = []
        for item in hits:
            pid = paper(db, item, cfg)
            if not pid:
                raise ValueError("Family screen and registry eligibility disagree")
            s = item["title"] + "\n" + item["summary"]
            rows.append(dict(pmid=item["pmid"], doi=item["doi"], pmcid=item["pmcid"],
                             paper=pid, wgs_language=int(bool(WHOLE_GENOME.search(s))), title=item["title"]))
        db.db.commit()
        db.save()
        render(db, ROOT)
        report(db, ROOT, day)
        rows_tsv(src / "family-mapping-hits.tsv", rows, ["pmid","doi","pmcid","paper","wgs_language","title"])
        window = json.loads((src / "search.json").read_bytes())
        summary = dict(source="PubMed ESearch and EFetch", publication_from=window["publication_from"],
                       through=window["publication_to"],
                       processed_utc=day, enumerated_pmids=len(ids), returned_records=len(ids)-len(missing),
                       with_abstract=with_abstract, not_returned_as_pubmed_articles=missing, family_candidates=len(rows),
                       unique_registry_papers=len({r["paper"] for r in rows}),
                       explicit_wgs_language=sum(r["wgs_language"] for r in rows))
        atomic(src / "family-mapping-screen.json", (json.dumps(summary,indent=2)+"\n").encode())
        print(json.dumps(summary))


if __name__ == "__main__":
    main()
