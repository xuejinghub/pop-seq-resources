from urllib.parse import urlsplit

"""Relational working database backed by an atomic, Git-versioned JSONL snapshot."""

from contextlib import contextmanager
import datetime as dt
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile

SCHEMA = {
    "sampling_places": "id TEXT PRIMARY KEY,project TEXT REFERENCES projects(id),sample TEXT,locality TEXT,latitude REAL,longitude REAL",
    "archive_census": "id TEXT PRIMARY KEY,samples INTEGER,runs INTEGER,taxa TEXT,source TEXT,sample_groups TEXT",
    "papers": "id TEXT PRIMARY KEY,doi TEXT,pmid TEXT,pmcid TEXT,title TEXT,authors TEXT,journal TEXT,published TEXT,kind TEXT,url TEXT,license TEXT,fulltext TEXT,availability TEXT,availability_location TEXT,design_hint TEXT,design_field TEXT",
    "identifiers": "id TEXT PRIMARY KEY,paper TEXT REFERENCES papers(id),source TEXT,url TEXT",
    "versions": "id TEXT PRIMARY KEY,paper TEXT REFERENCES papers(id),relation TEXT,target TEXT",
    "projects": "id TEXT PRIMARY KEY,title TEXT,taxon TEXT,url TEXT,origin TEXT",
    "samples": "id TEXT PRIMARY KEY,project TEXT REFERENCES projects(id),accession TEXT,alias TEXT,taxon TEXT,sex TEXT,strain TEXT",
    "documents": "id TEXT PRIMARY KEY,paper TEXT REFERENCES papers(id),source TEXT,kind TEXT,license TEXT,sha256 TEXT",
    "sample_relations": "id TEXT PRIMARY KEY,project TEXT REFERENCES projects(id),sample TEXT,relation TEXT,target TEXT,source TEXT",
    "runs": "id TEXT PRIMARY KEY,project TEXT REFERENCES projects(id),sample TEXT,taxon TEXT,strategy TEXT,platform TEXT,bases INTEGER,fastq TEXT,md5 TEXT,experiment TEXT,layout TEXT,model TEXT,bytes TEXT",
    "links": "id TEXT PRIMARY KEY,paper TEXT REFERENCES papers(id),project TEXT REFERENCES projects(id),relation TEXT,source TEXT,locator TEXT",
    "files": "id TEXT PRIMARY KEY,project TEXT REFERENCES projects(id),kind TEXT,url TEXT,record TEXT",
    "observations": "id TEXT PRIMARY KEY,paper TEXT REFERENCES papers(id),subject TEXT,attribute TEXT,value TEXT,source TEXT,locator TEXT,license TEXT,metric TEXT",
    "deposits": "id TEXT PRIMARY KEY,title TEXT,repository TEXT,url TEXT,related TEXT,updated TEXT",
    "deposit_files": "id TEXT PRIMARY KEY,deposit TEXT REFERENCES deposits(id),filename TEXT,url TEXT,bytes INTEGER,license TEXT",
    "events": "id TEXT PRIMARY KEY,day TEXT,entity TEXT,record TEXT,action TEXT",
    "completed": "id TEXT PRIMARY KEY,signature TEXT,day TEXT",
    "tasks": "id TEXT PRIMARY KEY,kind TEXT,target TEXT,payload TEXT,attempts INTEGER,next_try TEXT,error TEXT",
    "windows": "id TEXT PRIMARY KEY,source TEXT,mode TEXT,start TEXT,end TEXT,cursor TEXT,done INTEGER",
    "settings": "id TEXT PRIMARY KEY,value TEXT",
}
TABLES = tuple(SCHEMA)


def key(*parts):
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()


def atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(data)
        tmp = f.name
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


def dump(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class Store:
    def __init__(self, base):
        self.base = Path(base)
        self._captures = []
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        for table, definition in SCHEMA.items():
            self.db.execute(f"CREATE TABLE {table} ({definition})")
        self.db.executescript(
            "CREATE INDEX run_project ON runs(project); CREATE INDEX observation_paper ON observations(paper); CREATE INDEX paper_doi ON papers(doi);"
        )
        manifest = self.base / "manifest.json"
        self.old = (
            json.loads(manifest.read_text())
            if manifest.exists()
            else {"version": 1, "shards": []}
        )
        if self.old["version"] != 1:
            raise ValueError("Unsupported registry version")
        for shard in self.old["shards"]:
            table = shard["table"]
            name = shard["file"]
            if table not in SCHEMA or not re.fullmatch(
                r"[a-z_]+-[0-9a-f]+\.jsonl", name
            ):
                raise ValueError("Invalid registry manifest")
            data = (self.base / "objects" / name).read_bytes()
            if hashlib.sha256(data).hexdigest() != shard["sha256"]:
                raise ValueError("Registry shard checksum mismatch: " + name)
            for line in data.splitlines():
                self.put(table, **json.loads(line))
        self.db.commit()
        self.db.execute("PRAGMA foreign_keys=ON")

    def get(self, table, uid):
        return self.db.execute(f"SELECT * FROM {table} WHERE id=?", (uid,)).fetchone()

    def put(self, table, **values):
        if table not in SCHEMA:
            raise ValueError(table)
        names = list(values)
        if not set(names) <= set(x.split()[0] for x in SCHEMA[table].split(",")):
            raise ValueError("Unexpected column")
        # Sparse updates preserve verified metadata already stored by another source.
        cols = [k for k in names if k != "id"]
        setters = ",".join(k + "=excluded." + k for k in cols)
        predicate = " OR ".join(f"{table}.{k} IS NOT excluded.{k}" for k in cols)
        if not cols:
            return self.db.execute(
                f"INSERT INTO {table} (id) VALUES (?) ON CONFLICT(id) DO NOTHING",
                (values["id"],),
            ).rowcount
        result = self.db.execute(
            f"INSERT INTO {table} ({','.join(names)}) VALUES ({','.join('?' for _ in names)}) ON CONFLICT(id) DO UPDATE SET {setters} WHERE {predicate}",
            list(values.values()),
        )
        for table_name, seen in self._captures:
            if table_name == table:
                seen.add(values["id"])
        return result.rowcount

    @contextmanager
    def reconcile(self, table, paper, source, locator_prefix=None):
        # Remove stale evidence only after this exact source was parsed successfully.
        old = {
            r["id"]
            for r in self.db.execute(
                f"SELECT id,locator FROM {table} WHERE paper=? AND source=?",
                (paper, source),
            )
            if locator_prefix is None or r["locator"].startswith(locator_prefix)
        }
        seen = set()
        self._captures.append((table, seen))
        try:
            yield
        except BaseException:
            raise
        else:
            self.db.executemany(
                f"DELETE FROM {table} WHERE id=?", [(v,) for v in old - seen]
            )
        finally:
            self._captures.pop()

    def queue(self, kind, target, payload=None):
        uid = key(kind, target)
        prev = self.get("completed", uid)
        if (
            prev
            and prev["signature"] == key(payload or {})
            and (dt.date.today() - dt.date.fromisoformat(prev["day"])).days < 30
        ):
            return
        if not self.get("tasks", uid):
            self.put(
                "tasks",
                id=uid,
                kind=kind,
                target=target,
                payload=dump(payload or {}),
                attempts=0,
                next_try="",
                error="",
            )

    def counts(self):
        return {
            t: self.db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            for t in TABLES
        }

    def save(self):
        errors = self.db.execute("PRAGMA foreign_key_check").fetchone()
        if errors:
            raise ValueError("Broken registry relationship: " + str(tuple(errors)))
        shards = []
        folder = self.base / "objects"
        for table in TABLES:
            buckets = {}
            for row in self.db.execute(f"SELECT * FROM {table} ORDER BY id"):
                bucket = key(row["id"])[:1]
                buckets.setdefault(bucket, bytearray()).extend(
                    (dump(dict(row)) + "\n").encode()
                )
                if len(buckets[bucket]) >= 2_000_000:
                    self._shard(folder, table, buckets.pop(bucket), shards)
            for bucket in sorted(buckets):
                self._shard(folder, table, buckets[bucket], shards)
        manifest = {"version": 1, "shards": shards}
        if self.old != manifest or not (self.base / "manifest.json").exists():
            atomic(
                self.base / "manifest.json",
                (json.dumps(manifest, indent=2) + "\n").encode(),
            )
        current = {s["file"] for s in shards}
        for p in folder.glob("*.jsonl"):
            if (
                re.fullmatch(r"[a-z_]+-[0-9a-f]{64}\.jsonl", p.name)
                and p.name not in current
            ):
                p.unlink()
        self.old = manifest

    @staticmethod
    def _shard(folder, table, data, shards):
        digest = hashlib.sha256(data).hexdigest()
        name = f"{table}-{digest}.jsonl"
        if not (folder / name).exists():
            atomic(folder / name, data)
        shards.append(
            {"table": table, "file": name, "sha256": digest, "rows": data.count(b"\n")}
        )


def doi(value):
    s = re.sub(
        r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)",
        "",
        str(value or "").strip(),
        flags=re.I,
    ).lower()
    return s if re.fullmatch(r'10\.\d{4,9}/[^\s<>"]+', s) else ""


def accession_url(a):
    if a.startswith(("GVM", "CRA", "PRJCA")):
        return (
            "https://ngdc.cncb.ac.cn/gvm/getProjectDetail?project=" + a
            if a.startswith("GVM")
            else "https://ngdc.cncb.ac.cn/"
            + ("gsa/browse/" if a.startswith("CRA") else "bioproject/browse/")
            + a
        )
    if a.startswith("GSE"):
        return "https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc=" + a
    if a.startswith("CNP"):
        return "https://db.cngb.org/search/project/" + a + "/"
    return "https://www.ebi.ac.uk/ena/browser/view/" + a


def link(db, pid, acc, rel, source, locator):
    if not db.get("projects", acc):
        db.put("projects", id=acc, url=accession_url(acc), origin="article mention")
    db.put(
        "links",
        id=key(pid, acc, rel, source, locator),
        paper=pid,
        project=acc,
        relation=rel,
        source=source,
        locator=locator,
    )


def seed(db, root):
    if (root / "data/cohort-reviews.tsv").exists():
        from .directory import register_reviews

        register_reviews(db, root)
    digest = hashlib.sha256()
    for p in [root / "data/catalog.json", *sorted((root / "data/files").glob("*.tsv"))]:
        digest.update(p.name.encode())
        digest.update(p.read_bytes())
    signature = "3:" + digest.hexdigest()
    prev = db.get("settings", "catalog_hash")
    if prev and prev["value"] == signature:
        return
    for r in json.loads((root / "data/catalog.json").read_text()):
        study = r["id"]
        db.put(
            "projects",
            id=study,
            title=r["en"]["title"],
            taxon=r["en"]["taxon"],
            url="studies/" + study + ".html",
            origin="curated",
        )
        for label, url in r["sources"]:
            if "doi.org/" not in url:
                host = urlsplit(url).hostname
                pmc = (
                    re.search(r"/articles/(PMC[0-9]+)", url)
                    if host in ("pmc.ncbi.nlm.nih.gov", "www.ncbi.nlm.nih.gov")
                    else None
                )
                med = (
                    re.search(r"/([0-9]+)/?$", url)
                    if host == "pubmed.ncbi.nlm.nih.gov"
                    else None
                )
                if pmc or med:
                    field = "pmcid" if pmc else "pmid"
                    accession = (pmc or med)[1]
                    existing = db.db.execute(
                        "SELECT id FROM papers WHERE " + field + "=?", (accession,)
                    ).fetchone()
                    pid = existing[0] if existing else field + ":" + accession
                    if not existing:
                        db.put(
                            "papers",
                            id=pid,
                            **{field: accession},
                            url=url,
                            kind="publication",
                            fulltext="pending metadata",
                        )
                        db.queue("lookup_id", pid, {"field": field, "value": accession})
                    link(db, pid, study, "curated", url, "v0 catalogue")
                continue
            d = doi(url)
            if not d:
                continue
            # Repository DOIs name datasets and must not be counted as publications.
            if d.startswith(("10.5061/", "10.6084/", "10.5281/", "10.57760/")):
                if not db.get("deposits", d):
                    db.put(
                        "deposits",
                        id=d,
                        title=label,
                        url=url,
                        repository="curated source",
                        related=study,
                    )
                continue
            existing = db.db.execute(
                "SELECT id FROM papers WHERE doi=? LIMIT 1", (d,)
            ).fetchone()
            pid = existing[0] if existing else "doi:" + d
            if not db.get("papers", pid):
                db.put(
                    "papers",
                    id=pid,
                    doi=d,
                    url=url,
                    kind="publication",
                    fulltext="pending metadata",
                )
                db.queue("lookup", pid, {"doi": d})
            link(db, pid, study, "curated", url, "v0 catalogue")
        for suffix in ["runs", "variants"]:
            path = root / "data/files" / f"{study}-{suffix}.tsv"
            if not path.exists():
                continue
            with path.open(encoding="utf-8-sig") as f:
                for x in csv.DictReader(f, delimiter="\t"):
                    pr = x.get("study_accession") or study
                    if not db.get("projects", pr):
                        db.put(
                            "projects",
                            id=pr,
                            url=accession_url(pr),
                            origin="curated manifest",
                        )
                    if suffix == "runs":
                        if x["sample_accession"]:
                            db.put(
                                "samples",
                                id=key(pr, x["sample_accession"]),
                                project=pr,
                                accession=x["sample_accession"],
                                taxon=x["scientific_name"],
                            )
                        if not db.get("runs", x["run_accession"]):
                            db.put(
                                "runs",
                                id=x["run_accession"],
                                project=pr,
                                sample=x["sample_accession"],
                                taxon=x["scientific_name"],
                                strategy=x["library_strategy"],
                                fastq=x["fastq_urls"],
                            )
                    else:
                        u = (
                            x.get("archive_https")
                            or x.get("checked_https")
                            or x.get("submitted_ftp")
                            or ""
                        )
                        db.put(
                            "files",
                            id=key(study, u or x["archive_record"]),
                            project=study,
                            kind="author VCF",
                            url=u,
                            record=x["archive_record"],
                        )
    db.put("settings", id="catalog_hash", value=signature)
