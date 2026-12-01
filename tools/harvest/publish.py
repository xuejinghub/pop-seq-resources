"""Public projections of registry data for the existing bilingual Pages site."""

import csv
from html import escape
import io
import json
import re
from .store import atomic, key
from .ingest import valid_url


def esc(v):
    return escape(str(v or ""), quote=True)


def write(path, data):
    if not path.exists() or path.read_bytes() != data:
        atomic(path, data)


def anchor(label, url):
    return f'<a href="{esc(url)}">{esc(label)}</a>' if valid_url(url) else esc(label)


def tsv(path, rows):
    if not rows:
        return
    f = io.StringIO()
    writer = csv.writer(f, delimiter="\t", lineterminator="\n")
    writer.writerow(rows[0].keys())
    for r in rows:
        writer.writerow(
            [
                "'" + v
                if isinstance(v, str) and v.startswith(("=", "+", "-", "@"))
                else v
                for v in r
            ]
        )
    write(path, ("\ufeff" + f.getvalue()).encode())


def navigation(root):
    for lang in ("", "zh"):
        base = root / lang
        files = [
            base / (p + ".html")
            for p in ["index", "pedigree", "population", "credits", "lab"]
        ] + list((base / "studies").glob("*.html"))
        for path in files:
            if not path.exists():
                continue
            data = path.read_text()
            original = data

            def public_chrome(match):
                part = re.sub(
                    r'<a\b[^>]*href="(?:\.\./)?lab\.html"[^>]*>[^<]*</a>', "", match[0]
                )
                part = re.sub(
                    r"<span>(?:Cai Li Lab · Sun Yat-sen University|中山大学 · 李彩课题组)</span>",
                    "",
                    part,
                )
                return re.sub(
                    r'<a href="https://caililab\.org/">(?:Lab website|课题组官网) ↗</a>',
                    "",
                    part,
                )

            data = re.sub(
                r"<(?:nav|footer)\b.*?</(?:nav|footer)>",
                public_chrome,
                data,
                flags=re.S,
            )
            if original != data:
                write(path, data.encode())
            href = ("../" if path.parent.name == "studies" else "") + "discoveries.html"
            if re.search(
                r'<nav\b[^>]*>.*?href="(?:\.\./)?discoveries\.html".*?</nav>',
                data,
                re.S,
            ):
                continue
            tag = (
                f'<a href="{href}">'
                + ("文献与测序" if lang else "Literature &amp; sequencing")
                + "</a>"
            )
            data, count = re.subn(r"</nav>", tag + "</nav>", data, count=1)
            if count:
                write(path, data.encode())


def render(db, root):
    # Import only when rendering. The existing generator remains the site shell.
    from build import Edition

    entries = []
    expected_files = set()
    export = root / "data/discovery"
    docs = export / "records"
    navigation(root)
    from .directory import render_directory
    from collections import defaultdict

    cohorts = defaultdict(list)
    for dataset in render_directory(db, root):
        for pid in dataset["paper_ids"]:
            cohorts[pid].append(dataset)
    for typ, table in [
        ("paper", "papers"),
        ("project", "projects"),
        ("deposit", "deposits"),
    ]:
        for row in db.db.execute(f"SELECT * FROM {table} ORDER BY id"):
            r = dict(row)
            slug = key(typ, r["id"])[:24]
            obj = {"type": typ, **r}
            related = []
            manifest = ""
            if typ == "paper":
                facts = list(
                    db.db.execute(
                        "SELECT subject,attribute,value,source,locator,license FROM observations WHERE paper=? ORDER BY subject,locator,attribute",
                        (r["id"],),
                    )
                )
                obj["datasets"] = [
                    {k: v[k] for k in ("id", "taxon", "count", "archive_url")}
                    | {"unit": v["en"]["unit"], "depth": v["en"]["depth"]}
                    for v in cohorts[r["id"]]
                ]
                obj["sample_fact_rows"] = len(facts)
                obj["evidence_documents"] = [
                    dict(v)
                    for v in db.db.execute(
                        "SELECT source,kind,license,sha256 FROM documents WHERE paper=? ORDER BY source,kind",
                        (r["id"],),
                    )
                ]
                links = list(
                    db.db.execute(
                        "SELECT DISTINCT project,relation,source,locator FROM links WHERE paper=? ORDER BY project,locator",
                        (r["id"],),
                    )
                )
                obj["projects"] = [dict(v) for v in links]
                obj["versions"] = [
                    dict(v)
                    for v in db.db.execute(
                        "SELECT relation,target FROM versions WHERE paper=?", (r["id"],)
                    )
                ]
                related = [
                    (v["project"], key("project", v["project"])[:24], v["relation"])
                    for v in links
                ]
                if facts:
                    manifest = "-samples.tsv"
                    tsv(docs / (slug + manifest), facts)
            elif typ == "project":
                runs = list(
                    db.db.execute(
                        "SELECT id AS run,sample AS biosample,taxon,strategy,platform,model,layout,experiment,bases,fastq,bytes,md5 FROM runs WHERE project=? ORDER BY id",
                        (r["id"],),
                    )
                )
                obj["runs"] = len(runs)
                obj["biosamples"] = len(
                    {v["biosample"] for v in runs if v["biosample"]}
                )
                samples = list(
                    db.db.execute(
                        "SELECT accession,alias,taxon,sex,strain FROM samples WHERE project=? ORDER BY accession",
                        (r["id"],),
                    )
                )
                if samples:
                    tsv(docs / (slug + "-biosamples.tsv"), samples)
                    obj["biosamples_tsv"] = slug + "-biosamples.tsv"
                obj["biosample_relationships"] = [
                    dict(v)
                    for v in db.db.execute(
                        "SELECT sample,relation,target,source FROM sample_relations WHERE project=? ORDER BY sample,relation,target",
                        (r["id"],),
                    )
                ]
                obj["articles"] = [
                    dict(v)
                    for v in db.db.execute(
                        "SELECT DISTINCT paper,relation FROM links WHERE project=? ORDER BY paper",
                        (r["id"],),
                    )
                ]
                related = [
                    (v["paper"], key("paper", v["paper"])[:24], v["relation"])
                    for v in obj["articles"]
                ]
                if runs:
                    manifest = "-runs.tsv"
                    tsv(docs / (slug + manifest), runs)
                fs = list(
                    db.db.execute(
                        "SELECT kind,url,record FROM files WHERE project=? ORDER BY url",
                        (r["id"],),
                    )
                )
                if fs:
                    tsv(docs / (slug + "-files.tsv"), fs)
                    obj["files_tsv"] = slug + "-files.tsv"
            else:
                fs = list(
                    db.db.execute(
                        "SELECT filename,url,bytes,license FROM deposit_files WHERE deposit=? ORDER BY filename",
                        (r["id"],),
                    )
                )
                if fs:
                    manifest = "-files.tsv"
                    tsv(docs / (slug + manifest), fs)
            expected_files.add(slug + ".json")
            if manifest:
                obj["manifest"] = slug + manifest
            expected_files.update(
                n
                for n in (
                    obj.get("manifest"),
                    obj.get("files_tsv"),
                    obj.get("biosamples_tsv"),
                )
                if n
            )
            write(
                docs / (slug + ".json"),
                (json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode(),
            )
            entries.append(
                {
                    "slug": slug,
                    "type": typ,
                    "id": r["id"],
                    "title": r.get("title") or r["id"],
                    "taxon": r.get("taxon") or "",
                    "published": r.get("published") or "",
                    "stage": r.get("fulltext")
                    or r.get("origin")
                    or r.get("repository")
                    or "",
                    "kind": r.get("kind") or "",
                    "sources": r.get("url") or "",
                }
            )
            for lang in ("en", "zh"):
                ed = Edition(lang, [], [], root=root)
                t = ed.t
                prefix = (
                    "../" if lang == "en" else "../../"
                ) + "data/discovery/records/"
                fld = [(t("Record", "编号"), r["id"])]
                if typ == "paper":
                    fld.extend(
                        [
                            (t("Authors", "作者"), r.get("authors")),
                            (
                                t("Journal or server", "期刊或预印本平台"),
                                r.get("journal"),
                            ),
                            (t("Publication date", "发表日期"), r.get("published")),
                            (t("Article type", "文献类型"), r.get("kind")),
                            (t("Full-text processing", "全文处理"), r.get("fulltext")),
                            (t("Reuse licence", "许可"), r.get("license")),
                            (
                                t("Extracted fact rows", "提取字段行数"),
                                str(obj["sample_fact_rows"]),
                            ),
                        ]
                    )
                if typ == "project":
                    fld.extend(
                        [
                            (t("Taxon", "类群"), r.get("taxon")),
                            (t("Recorded runs", "已收录 Run"), str(obj["runs"])),
                            (
                                t(
                                    "Distinct BioSamples in these runs",
                                    "已收录 Run 中的 BioSample",
                                ),
                                str(obj["biosamples"]),
                            ),
                            (t("Source", "来源"), r.get("origin")),
                        ]
                    )
                if typ == "deposit":
                    fld.append((t("Repository", "仓储"), r.get("repository")))
                main = (
                    '<p><a href="../discoveries.html">← '
                    + t("Literature &amp; sequencing", "文献与测序")
                    + "</a></p>"
                )
                main += (
                    "<h1>"
                    + esc(r.get("title") or r["id"])
                    + '</h1><dl class="facts">'
                    + "".join(
                        "<div><dt>" + k + "</dt><dd>" + esc(v) + "</dd></div>"
                        for k, v in fld
                        if v
                    )
                    + "</dl>"
                )
                if typ == "paper":
                    main += "<h2>" + t("Dataset directory", "数据集目录") + "</h2>"
                    if cohorts[r["id"]]:
                        for dataset in cohorts[r["id"]]:
                            loc = ed.local(dataset)
                            main += (
                                f'<p><a href="../studies/{esc(dataset["id"])}.html">{esc(loc["title"])}</a><br>'
                                + esc(loc["taxon"])
                                + " · "
                                + esc(dataset["count"])
                                + " "
                                + esc(loc["unit"])
                                + " · "
                                + anchor(
                                    t("Data archive", "数据归档"),
                                    dataset["archive_url"],
                                )
                                + "</p>"
                            )
                    else:
                        main += (
                            "<p>"
                            + t(
                                "Species, cohort size and an accessible sequencing archive have yet to be confirmed together.",
                                "尚待联合核实物种、样本数及可访问的测序归档。",
                            )
                            + "</p>"
                        )
                    if r.get("availability"):
                        main += (
                            "<p>"
                            + esc(r["availability"])
                            + " · "
                            + esc(r["availability_location"])
                            + "</p>"
                        )
                if typ == "paper" and facts:
                    preview = "".join(
                        "<tr><td>"
                        + esc(f["subject"])
                        + "</td><td>"
                        + esc(f["attribute"])
                        + "</td><td>"
                        + esc(f["value"])
                        + "</td><td>"
                        + anchor(f["locator"], f["source"])
                        + "</td></tr>"
                        for f in facts[:20]
                    )
                    main += (
                        f"<h2>{t('Sample evidence', '样本证据')}</h2><p>{t('First 20 fact rows. Download the TSV for all rows and their licences.', '下列预览最多 20 个字段，TSV 含全部字段及其来源许可。')}</p><table><thead><tr>"
                        + "".join(
                            "<th>" + label + "</th>"
                            for label in (
                                t("Subject", "对象"),
                                t("Field", "字段"),
                                t("Value", "值"),
                                t("Source location", "证据位置"),
                            )
                        )
                        + "</tr></thead><tbody>"
                        + preview
                        + "</tbody></table>"
                    )
                if typ == "paper" and obj["versions"]:
                    refs = "".join(
                        "<li>"
                        + esc(v["relation"])
                        + " · "
                        + anchor(v["target"], "https://doi.org/" + v["target"])
                        + "</li>"
                        for v in obj["versions"]
                    )
                    main += (
                        "<h2>"
                        + t("Related publications and deposits", "关联论文与数据归档")
                        + "</h2><ul>"
                        + refs
                        + "</ul>"
                    )
                if related:
                    main += (
                        "<h2>"
                        + t("Linked evidence", "关联证据")
                        + "</h2><ul>"
                        + "".join(
                            f'<li><a href="{s}.html">{esc(label)}</a> · {esc(rel)}</li>'
                            for label, s, rel in sorted(set(related))
                        )
                        + "</ul>"
                    )
                side = "<h2>" + t("Sources and downloads", "来源与下载") + "</h2>"
                if valid_url(r.get("url") or ""):
                    side += (
                        "<p>"
                        + anchor(t("Original record ↗", "原始记录 ↗"), r["url"])
                        + "</p>"
                    )
                elif typ == "project" and r.get("origin") == "curated":
                    side += f'<p><a href="../studies/{esc(r["id"])}.html">{t("Curated dataset", "人工整理条目")}</a></p>'
                side += f'<a class="file-link" href="{prefix}{slug}.json">JSON ↓</a>'
                for file in sorted(
                    set(
                        filter(
                            None,
                            [
                                obj.get("manifest"),
                                obj.get("files_tsv"),
                                obj.get("biosamples_tsv"),
                            ],
                        )
                    )
                ):
                    side += f'<a class="file-link" href="{prefix}{esc(file)}">{esc(file.split("-")[-1])} ↓</a>'
                ed.shell(
                    "records/" + slug + ".html",
                    r.get("title") or r["id"],
                    f'<div class="frame detail-grid registry-detail"><article>{main}</article><aside class="sources">{side}</aside></div>',
                    section="discoveries.html",
                )
    page_names = {r["slug"] + ".html" for r in entries}
    for directory, keep in (
        (docs, expected_files),
        (root / "records", page_names),
        (root / "zh/records", page_names),
    ):
        for old in directory.glob("*"):
            if old.name not in keep and re.fullmatch(
                r"[0-9a-f]{24}(?:-(?:samples|runs|files|biosamples))?\.(?:html|json|tsv)",
                old.name,
            ):
                old.unlink()
    entries.sort(key=lambda x: (x["published"], x["id"]), reverse=True)
    write(
        export / "index.json",
        (json.dumps(entries, ensure_ascii=False, indent=1) + "\n").encode(),
    )
    for lang in ("en", "zh"):
        ed = Edition(lang, [], [], root=root)
        t = ed.t
        prefix = "" if lang == "en" else "../"
        title = t("Literature & sequencing", "文献与测序")
        labels = {
            "paper": t("Publication", "文献"),
            "project": t("Sequencing project", "测序项目"),
            "deposit": t("Data deposit", "数据归档"),
        }
        rows = "".join(
            f'<tr data-type="{r["type"]}"><td>{labels[r["type"]]}</td><td><a href="records/{r["slug"]}.html">{esc(r["title"])}</a><small class="accession">{esc(r["id"])}</small></td><td>{esc(r["taxon"] or r["kind"])}</td><td>{esc(r["published"])}</td></tr>'
            for r in entries
        )
        body = ed.pagehead(
            title,
            t(
                "Automatically discovered publications, preprints and archive records. Each sample fact links to its source.",
                "自动检索的论文、预印本及归档记录。样本字段附有原始证据，文章中提及某项目不代表全部样本均纳入研究。",
            ),
        )
        snapshot = root / "data/search/search.json"
        if snapshot.exists():
            search = json.loads(snapshot.read_text())
            hit = search["unique_tiab"]
            ctrl = search["unique_title_control"]
            body += f"""<section class="frame cohort-panel"><h2>{t("Literature screening", "文献初筛")}</h2>
            <p>{t("Publication dates", "发表日期")} {esc(search["publication_from"])} – {esc(search["publication_to"])} · PubMed</p>
            <p>{t("Sequencing and design terms in titles or abstracts", "题名或摘要匹配测序和研究设计词")} <b>{hit:,}</b> · {t("Title-only control", "相同词仅检索题名")} <b>{ctrl:,}</b></p>
            <p>{t("Screening hits require confirmation of species, cohort size and a public archive.", "初筛命中须进一步核实物种、队列规模与公共归档，才能进入数据集目录。")}</p>
            <div class="screening-links"><a href="{prefix}data/search/candidates.tsv">{t("Candidate PMIDs", "候选 PMID")} ↓</a><a href="{prefix}data/search/search.json">{t("Queries and counts", "检索式与计数")} ↓</a><a href="{prefix}data/search/screened.tsv">{t("Study review and release status", "论文核对与收录状态")} ↓</a></div></section>"""
        deposit_search = root / "data/search/deposit-search.json"
        if deposit_search.is_file():
            repo_search = json.loads(deposit_search.read_bytes())
            total = repo_search["unique_deposit_dois"]
            linked = repo_search["with_relation_candidates"]
            body += f"""<section class="frame cohort-panel"><h2>{t("Repository-first discovery", "从数据仓储反查论文")}</h2>
            <p>DataCite · {t("Distinct dataset DOIs", "去重数据集 DOI")} <b>{total:,}</b> · {t("With a related DOI to check", "有可核查的关联 DOI")} <b>{linked:,}</b></p>
            <p>{t("These counts describe deposits. Article and file evidence for the cohorts admitted in this release is available below.", "这里统计的是数据归档。下方的新增队列清单列出论文、样本数口径及实际数据入口。")}</p>
            <div class="screening-links"><a href="{prefix}data/search/deposit-search.json">{t("Repository queries", "仓储检索式")} ↓</a><a href="{prefix}data/search/expanded-cohorts.tsv">{t("Added cohorts and evidence", "新增队列与证据")} ↓</a></div></section>"""
        body += f'''<section class="frame catalog registry-list"><div class="catalog-heading"><h2>{t("Metadata registry", "元数据库")}</h2><a href="{prefix}data/datasets/articles.tsv">{t("Article evidence audit", "逐篇核对清单")} ↓</a><a href="{prefix}data/datasets/incomplete.tsv">{t("Incomplete cohorts", "待补全队列")} ↓</a><a href="{prefix}data/discovery/index.json">JSON ↓</a></div>
        <label>{t("Search", "搜索")} <input type="search" id="registry-query"></label>
        <select id="registry-type" aria-label="{t("Record type", "记录类型")}"><option value="">{t("All records", "全部记录")}</option>{"".join(f'<option value="{k}">{v}</option>' for k, v in labels.items())}</select>
        <p id="registry-count" aria-live="polite">{len(entries)}</p><table><thead><tr>{"".join("<th>" + s + "</th>" for s in (t("Record type", "类型"), t("Title / ID", "名称 / 编号"), t("Taxon / type", "类群 / 文献类型"), t("Published", "发表日期")))}</tr></thead><tbody id="registry-rows">{rows}</tbody></table></section>
        <script defer src="{prefix}assets/registry.js"></script>'''
        ed.shell("discoveries.html", title, body, section="discoveries.html")
