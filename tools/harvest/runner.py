"""Schedule bounded date windows, commit complete pages, and retry enrichment separately."""

import datetime as dt
import json
import re
from urllib.error import HTTPError

from .sources import SOURCES
from .store import key
from .ingest import ingest, process

PUBLIC = (
    "papers",
    "projects",
    "samples",
    "sample_relations",
    "documents",
    "runs",
    "files",
    "observations",
    "deposits",
    "deposit_files",
    "links",
    "versions",
)


def events(db, day):
    # One event per entity and day. An inserted row stays "added" when enriched.
    for t in PUBLIC:
        for event, name in [("INSERT", "added"), ("UPDATE", "updated")]:
            db.db.execute(f"""CREATE TEMP TRIGGER capture_{t}_{event} AFTER {event} ON {t} BEGIN
            INSERT INTO events(id,day,entity,record,action)
            SELECT '{day}/{t}/'||new.id,'{day}','{t}',new.id,'{name}'
            WHERE NOT EXISTS(SELECT 1 FROM events WHERE id='{day}/{t}/'||new.id); END""")


def add_window(db, mode, source, a, b):
    start, end = a.isoformat(), b.isoformat()
    uid = key(mode, source, start, end)
    if not db.get("windows", uid):
        db.put(
            "windows",
            id=uid,
            source=source,
            mode=mode,
            start=start,
            end=end,
            cursor="",
            done=0,
        )


def schedule(db, mode, start, end, cfg, sources):
    if start > end:
        raise ValueError("Invalid date range")
    for s in sources:
        row = db.get("settings", "last_scheduled/" + s)
        since = (
            dt.date.fromisoformat(row["value"]) + dt.timedelta(days=1)
            if mode == "daily" and row
            else start
        )
        while since <= end:
            if mode == "daily":
                until = since
                begin = since - dt.timedelta(days=cfg["overlap_days"] - 1)
            else:
                until = min(end, since + dt.timedelta(days=6))
                begin = since
            add_window(db, mode, s, begin, until)
            since = until + dt.timedelta(days=1)
        if mode == "daily" and (not row or row["value"] < end.isoformat()):
            db.put("settings", id="last_scheduled/" + s, value=end.isoformat())


def safe_error(e):
    if isinstance(e, HTTPError):
        return "HTTP " + str(e.code)
    return (
        re.sub(r"https?://\S+", "[endpoint]", str(e)).split("\n")[0][:170]
        or type(e).__name__
    )


def crawl(db, mode, client, cfg, sources, budget):
    summary = []
    for source in sources:
        pages = seen = 0
        error = ""
        while pages < budget:
            row = db.db.execute(
                "SELECT * FROM windows WHERE done=0 AND mode=? AND source=? ORDER BY start,end LIMIT 1",
                (mode, source),
            ).fetchone()
            if row is None:
                break
            try:
                records, nxt = SOURCES[source](
                    client, row["start"], row["end"], row["cursor"], mode, cfg
                )
                if nxt and nxt == row["cursor"]:
                    raise ValueError("Source did not advance its cursor")
                with db.db:
                    for record in records:
                        ingest(db, record, cfg)
                    db.put("windows", id=row["id"], cursor=nxt, done=int(not nxt))
                seen += len(records)
                pages += 1
                db.save()
            except Exception as e:
                error = safe_error(e)
                break
        pending = db.db.execute(
            "SELECT COUNT(*) FROM windows WHERE source=? AND mode=? AND done=0",
            (source, mode),
        ).fetchone()[0]
        summary.append(
            {
                "mode": mode,
                "source": source,
                "pages": pages,
                "inspected": seen,
                "pending_windows": pending,
                "error": error,
            }
        )
    return summary


def enrich(db, client, cfg, n, day, preferred=None):
    result = []
    # New child tasks can run in the same invocation. Avoid running a broken task
    # more than once before its retry date.
    for slot in range(n):
        sql = "SELECT * FROM tasks WHERE next_try<=?"
        params = [day]
        if preferred:
            sql += " AND (target=? OR json_extract(payload,'$.paper')=? OR json_extract(payload,'$.doi')=? OR json_extract(payload,'$.accession') IN (SELECT project FROM links WHERE paper=?) OR target IN (SELECT project FROM links WHERE paper=?))"
            params += [
                preferred,
                preferred,
                preferred.removeprefix("doi:"),
                preferred,
                preferred,
            ]
        # Reserve a quarter of the budget for pedigree documents and their linked
        # archives. Keep the other slots and the single-article path unchanged.
        if not preferred and slot % 4 == 0:
            if slot % 8 == 0:
                priority = """kind IN ('fulltext','lookup','pdf') AND EXISTS
                    (SELECT 1 FROM papers p WHERE p.id=tasks.target AND p.design_hint='pedigree')"""
            else:
                priority = """kind='archive' AND EXISTS
                    (SELECT 1 FROM links l JOIN papers p ON p.id=l.paper
                     WHERE l.project=json_extract(tasks.payload,'$.accession')
                     AND l.relation IN ('data availability statement','reviewed cohort','archive literature cross-reference','curated')
                     AND p.design_hint='pedigree')"""
            sql += " ORDER BY CASE WHEN " + priority + " THEN 0 ELSE 1 END, "
        else:
            sql += " ORDER BY "
        sql += "attempts, CASE kind WHEN 'screen_snapshot' THEN 0 WHEN 'lookup' THEN 2 WHEN 'archive' THEN 3 ELSE 1 END, rowid LIMIT 1"
        task = db.db.execute(sql, params).fetchone()
        if task is None:
            break
        try:
            with db.db:
                done = process(db, task, client, cfg)
                if done:
                    payload = json.loads(task["payload"])
                    if task["kind"] == "archive":
                        payload["offset"] = 0
                    db.put("completed", id=task["id"], signature=key(payload), day=day)
                    db.db.execute("DELETE FROM tasks WHERE id=?", (task["id"],))
            result.append((task["kind"], ""))
            db.save()
        except Exception as e:
            attempts = task["attempts"] + 1
            err = safe_error(e)
            db.put(
                "tasks",
                id=task["id"],
                attempts=attempts,
                next_try=(
                    dt.date.fromisoformat(day)
                    + dt.timedelta(days=min(14, 2 ** min(attempts - 1, 4)))
                ).isoformat(),
                error=err,
            )
            db.db.commit()
            result.append((task["kind"], err))
    return result


def schedule_snapshot(db, path, day, batch_size=40):
    """Schedule at most two batches a day and keep the cursor with the queued work."""
    import csv
    import hashlib

    if not path.is_file():
        return
    signature = hashlib.sha256(path.read_bytes()).hexdigest()
    setting = "screening_cursor/" + signature
    old = db.get("settings", setting)
    state = json.loads(old["value"]) if old else {"offset": 0, "day": ""}
    if state["day"] == day:
        return
    room = (
        2
        - db.db.execute(
            "select count(*) from tasks where kind='screen_snapshot'"
        ).fetchone()[0]
    )
    if room <= 0:
        return
    with path.open(encoding="utf-8-sig") as f:
        ids = sorted(
            {
                r["pmid"]
                for r in csv.DictReader(f, delimiter="\t")
                if r["pmid"].isdigit()
            },
            key=key,
        )
    offset = state["offset"]
    for _ in range(room):
        batch = ids[offset : offset + batch_size]
        if not batch:
            break
        db.queue("screen_snapshot", signature[:16] + "/" + str(offset), {"ids": batch})
        offset += len(batch)
    db.put("settings", id=setting, value=json.dumps({"offset": offset, "day": day}))
