#!/usr/bin/env python3
"""Maintain the public PopSeq metadata registry and render its GitHub Pages views."""

import argparse
import datetime as dt
import fcntl
import json
import os
from pathlib import Path
import re
import smtplib
import sqlite3
import ssl
import sys
from email.message import EmailMessage
from email.utils import parseaddr
from urllib.parse import urlsplit

from harvest import ingest
from harvest.extract import parse_jats, spreadsheet, supplement_names, xml, text
from harvest.net import Client
from harvest.publish import render, write
from harvest.runner import crawl, enrich, events, schedule
from harvest.sources import SOURCES, paper_epmc, EPMC
from harvest.net import address
from harvest.store import Store, seed, doi, key

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "data/registry"


def utcday():
    return dt.datetime.now(dt.timezone.utc).date()


def report(db, root, day, metrics=(), jobs=()):
    directory = root / "data/reports"
    jsonpath = directory / (day + ".json")
    old = json.loads(jsonpath.read_text()) if jsonpath.exists() else {}
    history = {f"{a['mode']}/{a['source']}": a for a in old.get("sources", [])}
    for new in metrics:
        group = new["mode"] + "/" + new["source"]
        prev = history.get(group, {})
        history[group] = {
            **new,
            "pages": prev.get("pages", 0) + new["pages"],
            "inspected": prev.get("inspected", 0) + new["inspected"],
        }
    changes = [
        dict(r)
        for r in db.db.execute(
            "SELECT entity,action,count(*) AS n FROM events WHERE day=? GROUP BY entity,action ORDER BY entity,action",
            (day,),
        )
    ]
    newpapers = [
        dict(r)
        for r in db.db.execute(
            "SELECT p.id,p.title,p.url,p.fulltext FROM events e JOIN papers p ON p.id=e.record WHERE day=? AND entity='papers' ORDER BY p.id",
            (day,),
        )
    ]
    outstanding = [
        dict(r)
        for r in db.db.execute(
            "SELECT kind,count(*) AS n FROM tasks GROUP BY kind ORDER BY kind"
        )
    ]
    problems = [
        dict(r)
        for r in db.db.execute(
            "SELECT kind,target,attempts,next_try,error FROM tasks WHERE error!='' ORDER BY attempts DESC,id LIMIT 25"
        )
    ]
    snapshot = {
        "date_utc": day,
        "changes": changes,
        "sources": list(history.values()),
        "papers": newpapers,
        "queue": outstanding,
        "retry_examples": problems,
        "totals": db.counts(),
    }
    write(
        jsonpath, (json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n").encode()
    )

    def plain(s):
        return re.sub(r"[\r\n<>]", " ", str(s or ""))[:350]

    lines = [
        f"# PopSeq Atlas 数据日报 · {day} UTC",
        "",
        *[
            "- " + r["entity"] + " / " + r["action"] + "：" + str(r["n"])
            for r in changes
        ],
    ]
    if not changes:
        lines.append("本日尚无已入库的新增或变更记录。")
    lines += ["", "## 数据源", ""]
    lines += [
        "- "
        + r["source"]
        + " ("
        + r["mode"]
        + ")：读取 "
        + str(r["pages"])
        + " 页，检查 "
        + str(r["inspected"])
        + " 条来源记录，待完成窗口 "
        + str(r["pending_windows"])
        + "。"
        + plain(r["error"])
        for r in history.values()
    ]
    lines += ["", "## 论文与预印本", ""] + [
        "- "
        + plain(r["title"] or r["id"])
        + " · "
        + plain(r["url"])
        + " · "
        + plain(r["fulltext"])
        for r in newpapers[:60]
    ]
    lines += (
        ["", "## 待补与重试", ""]
        + ["- " + r["kind"] + "：" + str(r["n"]) for r in outstanding]
        + [
            "- "
            + plain(r["target"])
            + " · "
            + plain(r["error"])
            + " · "
            + r["next_try"]
            for r in problems[:10]
        ]
    )
    lines += ["", "完整结果及未列出的文献见同名 JSON 日报。"]
    path = directory / (day + ".md")
    write(path, ("\n".join(lines) + "\n").encode())
    return path


def mail(path):
    required = ["SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD", "MAIL_FROM", "ADMIN_EMAIL"]
    missing = [k for k in required if not os.environ.get(k)]
    if missing:
        raise ValueError("Missing email configuration: " + ", ".join(missing))
    recipient = os.environ["ADMIN_EMAIL"]
    sender = os.environ["MAIL_FROM"]
    for addr in (recipient, sender):
        if parseaddr(addr)[1] != addr or not re.fullmatch(r"[^@\s,;]+@[^@\s,;]+", addr):
            raise ValueError("Invalid email address")
    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = recipient
    msg["Subject"] = "PopSeq Atlas 每日采集报告 " + path.stem
    msg["Message-ID"] = (
        "<popseq-"
        + key(os.getenv("GITHUB_REPOSITORY", "local"), path.stem, recipient)[:36]
        + "@"
        + sender.split("@")[1]
        + ">"
    )
    msg.set_content(path.read_text(encoding="utf8"))
    js = path.with_suffix(".json")
    msg.add_attachment(
        js.read_bytes(), maintype="application", subtype="json", filename=js.name
    )
    host = os.environ["SMTP_HOST"]
    port = int(os.getenv("SMTP_PORT") or 587)
    if port == 465:
        client = smtplib.SMTP_SSL(
            host, port, timeout=30, context=ssl.create_default_context()
        )
    else:
        client = smtplib.SMTP(host, port, timeout=30)
        client.starttls(context=ssl.create_default_context())
    with client:
        client.login(os.environ["SMTP_USER"], os.environ["SMTP_PASSWORD"])
        client.send_message(msg)


def local_article(db, client, args, cfg):
    raw = args.jats.read_bytes()
    doc = xml(raw)
    meta = doc.find("./front/article-meta")
    if meta is None:
        raise ValueError("Missing JATS article metadata")
    ids = {v.get("pub-id-type"): text(v) for v in meta.findall("article-id")}
    d = doi(ids.get("doi"))
    expected = doi(args.doi)
    if not expected or d != expected:
        raise ValueError("Article DOI mismatch")
    docid = ids.get("pmcid", "")
    url = "https://doi.org/" + d
    if re.fullmatch(r"PMC\d+", docid):
        url = ingest.EPMC + "/" + docid + "/fullTextXML"
    authors = ", ".join(
        " ".join(
            filter(
                None, [text(a.find("name/given-names")), text(a.find("name/surname"))]
            )
        )
        for a in meta.findall("contrib-group/contrib")
        if a.find("name") is not None
    )
    pd = meta.find("pub-date[@pub-type='epub']")
    if pd is None:
        pd = meta.find("pub-date")
    published = (
        "-".join(
            text(pd.find(k)).zfill(2)
            for k in ("year", "month", "day")
            if pd.find(k) is not None
        )
        if pd is not None
        else ""
    )
    pid = ingest.paper(
        db,
        dict(
            type="paper",
            source="JATS",
            source_id=d,
            doi=d,
            pmid=ids.get("pmid", ""),
            pmcid=docid,
            title=text(meta.find("title-group/article-title")),
            authors=authors,
            journal=text(
                doc.find("./front/journal-meta/journal-title-group/journal-title")
            ),
            published=published,
            kind="publication",
            url="https://doi.org/" + d,
        ),
        cfg,
        force=True,
    )
    root = parse_jats(db, pid, raw, url)
    if root is None:
        raise ValueError("No supported open licence in JATS")
    for (a,) in db.db.execute(
        "SELECT DISTINCT project FROM links WHERE paper=?", (pid,)
    ):
        ingest.archive_jobs(db, a)
    # Reuse exactly the archive filename declared by the article. The download
    # URL gives each supplementary table a citable original source.
    for spec in args.supplement:
        name, url, path = spec
        if (
            name not in supplement_names(root)
            or urlsplit(url).path.split("/")[-1] != name
            or not ingest.valid_url(url)
        ):
            raise ValueError("Undeclared supplement or URL mismatch: " + name)
        if Path(path).stat().st_size > 12_000_000:
            raise ValueError("Supplement exceeds limit")
        spreadsheet(
            db,
            pid,
            Path(path).read_bytes(),
            name,
            url,
            name,
            db.get("papers", pid)["license"],
        )
    return pid


def hydrate(db, client, cfg):
    pending = [
        r[0]
        for r in db.db.execute(
            "SELECT doi FROM papers WHERE doi IS NOT NULL AND (title IS NULL OR pmid IS NULL) ORDER BY doi"
        )
    ]
    for start in range(0, len(pending), 6):
        batch = pending[start : start + 6]
        query = " OR ".join('DOI:"' + d + '"' for d in batch)
        out = client.json(
            address(
                EPMC + "/search",
                query=query,
                resultType="core",
                format="json",
                pageSize=100,
            )
        )
        with db.db:
            for item in out["resultList"]["result"]:
                d = doi(item.get("doi"))
                if d not in batch:
                    continue
                ingest.paper(db, paper_epmc(item), cfg, force=True)
                db.db.execute(
                    "DELETE FROM tasks WHERE id=?", (key("lookup", "doi:" + d),)
                )
        db.save()


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="mode", required=True)
    for mode in ("init", "render", "status", "hydrate"):
        sub.add_parser(mode)
    exp = sub.add_parser("sqlite")
    exp.add_argument("output", type=Path)
    m = sub.add_parser("email")
    m.add_argument("--date", type=dt.date.fromisoformat, default=utcday())
    m.add_argument("--record-delivery", action="store_true")
    for mode in ("daily", "history", "enrich", "article"):
        q = sub.add_parser(mode)
        q.add_argument("--jobs", type=int, default=24)
        if mode in ("history", "daily"):
            q.add_argument("--sources", nargs="+", choices=sorted(SOURCES))
            q.add_argument(
                "--pages",
                type=int,
                default=10,
                help="Page budget per source and mode, resumable",
            )
            q.add_argument(
                "--end",
                type=dt.date.fromisoformat,
                default=utcday() - dt.timedelta(days=1),
            )
        if mode == "history":
            q.add_argument("--start", type=dt.date.fromisoformat, required=True)
        if mode == "article":
            q.add_argument("--doi", required=True)
            q.add_argument("--jats", type=Path)
            q.add_argument(
                "--supplement",
                action="append",
                nargs=3,
                default=[],
                metavar=("ARCHIVE_NAME", "SOURCE_URL", "LOCAL_FILE"),
            )
    return p


def main():
    args = parser().parse_args()
    mode = args.mode
    if mode == "email":
        path = ROOT / "data/reports" / (str(args.date) + ".md")
        receipt = ROOT / "data/reports" / (str(args.date) + ".delivered.json")
        if args.record_delivery and receipt.exists():
            print("Report already delivered for this date")
            return 0
        mail(path)
        if args.record_delivery:
            import hashlib

            write(
                receipt,
                (
                    json.dumps(
                        {
                            "day": str(args.date),
                            "report_sha256": hashlib.sha256(
                                path.read_bytes()
                            ).hexdigest(),
                        }
                    )
                    + "\n"
                ).encode(),
            )
        print("SMTP accepted report")
        return 0
    cfg = json.loads((ROOT / "tools/harvest/config.json").read_text())
    from harvest.directory import genus_groups, reviews

    cfg["taxon_terms"] = sorted(
        set(cfg["taxon_terms"]) | set(genus_groups(reviews(ROOT).values()))
    )
    runtime = ROOT / "tmp/metadata-agent"
    runtime.mkdir(parents=True, exist_ok=True)
    with (runtime / "writer.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        db = Store(BASE)
        day = str(utcday())
        if mode == "status":
            print(json.dumps(db.counts()))
            return 0
        if mode == "sqlite":
            if args.output.exists():
                raise ValueError("Output already exists")
            with sqlite3.connect(args.output) as output:
                db.db.backup(output)
                if (ROOT / "data/datasets/index.json").exists():
                    from harvest.directory import export_directory

                    export_directory(output, ROOT)
            return 0
        if mode == "render":
            render(db, ROOT)
            return 0
        seed(db, ROOT)
        db.db.commit()
        events(db, day)
        client = Client()
        metrics = []
        tasks = []
        if mode in ("daily", "history"):
            if not 1 <= args.pages <= 1000:
                raise ValueError("pages must be 1–1000")
            selected = args.sources or cfg["sources"]
            if not selected:
                raise ValueError("At least one source required")
            if mode == "daily" and args.jobs and "pubmed" in selected:
                from harvest.runner import schedule_snapshot

                schedule_snapshot(db, ROOT / "data/search/candidates.tsv", day)
            schedule(
                db,
                mode,
                args.start if mode == "history" else args.end,
                args.end,
                cfg,
                selected,
            )
            db.db.commit()
            db.save()
            metrics = crawl(db, mode, client, cfg, selected, args.pages)
            if mode == "daily":
                metrics += crawl(db, "history", client, cfg, selected, args.pages)
        if mode == "hydrate":
            hydrate(db, client, cfg)
        focus = None
        if mode == "article":
            if not doi(args.doi):
                raise ValueError("Invalid DOI")
            if args.jats:
                with db.db:
                    focus = local_article(db, client, args, cfg)
            else:
                focus = "doi:" + doi(args.doi)
                db.queue("lookup", focus, {"doi": doi(args.doi)})
        if mode not in ("init", "render", "hydrate"):
            if not 0 <= args.jobs <= 5000:
                raise ValueError("jobs must be 0–5000")
            db.db.commit()
            tasks = enrich(db, client, cfg, args.jobs, day, focus)
        db.save()
        render(db, ROOT)
        if mode != "init":
            print(report(db, ROOT, day, metrics, tasks).relative_to(ROOT))
        print(json.dumps(db.counts(), sort_keys=True))
        due = [s for s in metrics if s["mode"] == "daily" and (s["pages"] or s["error"])]
        if due and all(s["error"] and not s["pages"] for s in due):
            print("All due daily discovery sources failed. See the report.", file=sys.stderr)
            return 3
        if any(s["error"] for s in metrics) or any(e for _, e in tasks):
            print("Some sources require retry. See the report.", file=sys.stderr)
            return 2
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
