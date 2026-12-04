import datetime as dt
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
import zipfile
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from harvest.store import Store
from harvest.extract import parse_jats, spreadsheet
from harvest.ingest import paper, ingest
from harvest.publish import render
from harvest.sources import ena_page, eligible, epmc, family_candidate
from harvest.runner import schedule, crawl, events, enrich
from metadata_agent import mail, report

DOI = "10.1234/test"
PAPER = "doi:" + DOI
CFG = json.loads((ROOT / "tools/harvest/config.json").read_text())


def jats(license="by/4.0", depth="31", acc="PRJEB12345"):
    return f"""<article xmlns:xlink="http://www.w3.org/1999/xlink"><front><article-meta><article-id pub-id-type="doi">{DOI}</article-id>
    <permissions><license xlink:href="https://creativecommons.org/licenses/{license}/"/></permissions></article-meta></front><body><sec>
    <p>Whole-genome sequencing of 12 chickens. Data available from {acc}.</p><table-wrap id="tbl2"><table><tr><th>Sample ID</th><th>Depth</th><th>Sex</th></tr>
    <tr><td>CK-7</td><td>{depth}</td><td>F</td></tr></table></table-wrap><supplementary-material><media xlink:href="samples.csv"/></supplementary-material>
    </sec></body><back><ref-list><ref>PRJEB99999</ref></ref-list></back></article>""".encode()


class DBTests(unittest.TestCase):
    def setUp(self):
        temp = ROOT / "tmp"
        temp.mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=temp)
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.store = Store(self.base / "data/registry")
        self.addCleanup(self.store.db.close)
        self.store.put("papers", id=PAPER, doi=DOI, title="Test paper")

    def test_family_map_discovery_and_promotion_of_prior_design_hint(self):
        db = self.store
        db.put("papers", id=PAPER, design_hint="population", design_field="abstract")
        entry = dict(type="paper", source="PubMed", source_id="1", doi=DOI,
                     title="Recombination variation in stickleback fish",
                     summary="Whole-genome sequencing of nuclear families mapped crossovers.",
                     family_mapping_screen=True)
        self.assertTrue(family_candidate(entry, CFG))
        self.assertEqual(ingest(db, entry, CFG), PAPER)
        self.assertEqual(db.get("papers", PAPER)["design_hint"], "pedigree")
        self.assertEqual(db.get("papers", PAPER)["design_field"], "abstract")
        ingest(db, dict(entry, source="Europe PMC", family_mapping_screen=False,
                        summary="Population genomics of stickleback."), CFG)
        self.assertEqual(db.get("papers", PAPER)["design_hint"], "pedigree")
        clinical = dict(entry, doi="10.1234/control", source_id="2",
                        title="De novo mutations and preterm birth",
                        summary="We sequenced whole genomes of human trios. Mouse orthologs supported the findings.")
        self.assertFalse(family_candidate(clinical, CFG))
        self.assertIsNone(ingest(db, clinical, CFG))

    def test_focused_source_keeps_full_page_cursor(self):
        class Page:
            def json(self, url):
                query = parse_qs(urlsplit(url).query)["query"][0]
                self.date_query = "FIRST_IDATE" in query and "UPDATE_DATE" in query
                return {"resultList": {"result": [{"id": str(i)} for i in range(25)]},
                        "nextCursorMark": "next"}
        client = Page()
        records, cursor = epmc(client, "2024-06-05", "2024-06-05", "", "daily",
                               CFG, "family_mapping_query")
        self.assertTrue(client.date_query)
        self.assertEqual((len(records), cursor), (25, "next"))
        self.assertTrue(all(row["family_mapping_screen"] for row in records))

    def test_pedigree_documents_and_archives_get_bounded_queue_slots(self):
        from harvest.store import link
        db = self.store
        db.put("papers", id=PAPER, design_hint="pedigree")
        accession = "PRJNA100001"
        link(db, PAPER, accession, "data availability statement", "https://example.org", "sec[2]")
        for i in range(8):
            db.queue("lookup", "regular" + str(i), {})
        db.queue("fulltext", PAPER, {"paper": PAPER})
        db.queue("archive", accession + "/read_run", {"accession": accession})
        reached = []
        def record(_db, task, client, cfg):
            reached.append(task["kind"])
            return True
        with patch("harvest.runner.process", side_effect=record):
            enrich(db, None, CFG, 5, "2026-12-04")
        self.assertEqual(reached, ["fulltext", "lookup", "lookup", "lookup", "archive"])

    def test_facts_and_revisions(self):
        s = self.store
        for depth in ("31", "32", "32"):
            parse_jats(s, PAPER, jats(depth=depth), "https://example.org/full")
        facts = [dict(r) for r in s.db.execute("SELECT * FROM observations")]
        self.assertEqual(len(facts), 2)
        self.assertIn("32", {r["value"] for r in facts})
        self.assertEqual({r["license"] for r in facts}, {"CC BY 4.0"})
        self.assertEqual(
            [r[0] for r in s.db.execute("SELECT project FROM links")], ["PRJEB12345"]
        )
        self.assertEqual(
            s.db.execute("SELECT COUNT(*) FROM documents").fetchone()[0], 1
        )
        with self.assertRaises(ValueError):
            parse_jats(
                s,
                PAPER,
                jats().replace(DOI.encode(), b"10.1234/wrong"),
                "https://example.org/full",
            )

    def test_no_unlicensed_extraction(self):
        s = self.store
        for license in ("by-nc/4.0", "by-nd/4.0", "unknown"):
            self.assertIsNone(
                parse_jats(s, PAPER, jats(license), "https://example.org/full")
            )
        self.assertFalse(s.counts()["observations"])

    def test_discovery_through_supplement_and_site_download(self):
        store = self.store
        day = dt.date.today()
        schedule(store, "history", day, day, CFG, ["europepmc"])
        package = io.BytesIO()
        with zipfile.ZipFile(package, "w") as archive:
            archive.writestr(
                "author/samples.csv", "Sample ID,Father,Depth\nBird-2,Bird-1,34\n"
            )
            archive.writestr("unlisted.csv", "Sample ID,Depth\nUnexpected,400\n")

        class Source:
            def json(self, url):
                assert "/search?" in url
                return {
                    "resultList": {
                        "result": [
                            dict(
                                source="MED",
                                id="10",
                                doi=DOI,
                                pmcid="PMC11111",
                                title="Whole genome sequencing of chicken pedigrees",
                            )
                        ]
                    }
                }

            def bytes(self, url, *args):
                if url.endswith("/fullTextXML"):
                    return jats()
                if url.endswith("/supplementaryFiles"):
                    return package.getvalue()
                raise AssertionError(url)

        client = Source()
        self.assertFalse(
            crawl(store, "history", client, CFG, ["europepmc"], 1)[0]["error"]
        )
        self.assertEqual(
            enrich(store, client, CFG, 2, day.isoformat(), PAPER),
            [("fulltext", ""), ("supplements", "")],
        )
        render(store, self.base)
        directory = self.base / "data/discovery/records"
        index = json.loads((self.base / "data/discovery/index.json").read_text())
        slug = next(r["slug"] for r in index if r["id"] == PAPER)
        detail = json.loads((directory / (slug + ".json")).read_text())
        self.assertEqual(len(detail["evidence_documents"]), 2)
        download = directory / detail["manifest"]
        self.assertIn("samples.csv:row 2:col 3", download.read_text())
        self.assertNotIn("Unexpected", download.read_text())
        for prefix in ("", "zh"):
            html = (self.base / prefix / "records" / (slug + ".html")).read_text()
            self.assertIn(download.name, html)
        store.db.execute("DELETE FROM observations")
        render(store, self.base)
        self.assertFalse(download.exists())

    def test_supplement_csv_and_stale_fields(self):
        s = self.store
        src = "https://example.org/samples.csv"
        for rows in [
            b"Sample,Breed,Father,Mother\nP1,B,F1,M1\n",
            b"Sample,Breed,Mother\nP1,New,M1\n",
        ]:
            spreadsheet(s, PAPER, rows, "samples.csv", src, "samples.csv", "CC BY 4.0")
        self.assertEqual(
            {
                (r["attribute"], r["value"])
                for r in s.db.execute("SELECT * FROM observations")
            },
            {("breed", "New"), ("dam", "M1")},
        )

    def test_shards_and_corruption(self):
        s = self.store
        s.put("deposits", id="test")
        s.put("deposit_files", id="file", deposit="test", filename="sample.csv")
        s.save()
        a = (s.base / "manifest.json").read_bytes()
        reopened = Store(s.base)
        self.addCleanup(reopened.db.close)
        reopened.save()
        self.assertEqual(a, (s.base / "manifest.json").read_bytes())
        part = next((s.base / "objects").glob("papers-*.jsonl"))
        part.write_bytes(b"invalid")
        with self.assertRaises(ValueError):
            Store(s.base)

    def test_duplicate_article_and_technical_runs(self):
        s = self.store
        common = dict(
            type="paper",
            source="PubMed",
            source_id="77",
            title="Sequencing in a chicken pedigree",
            pmid="77",
            url="https://example.org/77",
            summary="Population genomics",
        )
        pid = paper(s, common, CFG, True)
        self.assertEqual(
            pid,
            paper(
                s, dict(common, doi="10.1234/missing", source="Europe PMC"), CFG, True
            ),
        )
        sample = dict(
            type="run",
            study_accession="PRJEB12345",
            study_title="Whole genome study of a chicken population",
            scientific_name="Gallus gallus",
            sample_accession="SAMEA12345",
            sample_alias="CK-7",
            library_strategy="WGS",
            base_count="1000",
        )
        for run in ["ERR12345", "ERR12346", "ERR12345"]:
            ingest(s, dict(sample, run_accession=run), CFG)
        self.assertEqual(s.counts()["samples"], 1)
        self.assertEqual(s.counts()["runs"], 2)

    def test_page_failure_resumes(self):
        s = self.store
        events(s, "2026-11-30")
        d = dt.date(2024, 1, 1)
        schedule(s, "history", d, d, CFG, ["fake"])
        stages = []

        def page(client, start, end, cursor, mode, cfg):
            stages.append(cursor)
            if len(stages) == 2:
                raise TimeoutError("probe")
            return [], ("page2" if not cursor else "")

        with patch.dict("harvest.runner.SOURCES", fake=page):
            first = crawl(s, "history", None, CFG, ["fake"], 3)
            self.assertEqual(first[0]["pending_windows"], 1)
            s = Store(s.base)
            self.addCleanup(s.db.close)
            second = crawl(s, "history", None, CFG, ["fake"], 1)
        self.assertEqual(stages, ["", "page2", "page2"])
        self.assertEqual(second[0]["pending_windows"], 0)

    def test_daily_catchup(self):
        d = dt.date(2024, 1, 10)
        s = self.store
        schedule(s, "daily", d, d, CFG, ["sra"])
        schedule(s, "daily", d, d + dt.timedelta(days=3), CFG, ["sra"])
        self.assertEqual(s.counts()["windows"], 4)

    def test_queue_retry(self):
        s = self.store
        s.queue("lookup", "x", {"doi": "10.1234/x"})
        with patch("harvest.runner.process", side_effect=TimeoutError("retry")):
            enrich(s, None, CFG, 3, "2026-11-30")
        task = s.db.execute("SELECT * FROM tasks").fetchone()
        self.assertEqual(task["attempts"], 1)
        self.assertEqual(task["next_try"], "2026-12-01")

    def test_report_mail(self):
        s = self.store
        events(s, "2026-11-30")
        s.put("papers", id="p", title="one")
        s.put("papers", id="p", title="two")
        path = report(s, self.base, "2026-11-30")
        self.assertIn("papers / added：1", path.read_text())
        with (
            patch.dict(
                os.environ,
                dict(
                    SMTP_HOST="test",
                    SMTP_USER="user",
                    SMTP_PASSWORD="test",
                    ADMIN_EMAIL="reader@example.org",
                    MAIL_FROM="bot@example.org",
                    SMTP_PORT="465",
                ),
            ),
            patch("smtplib.SMTP_SSL") as smtp,
        ):
            mail(path)
            args = smtp.return_value.send_message.call_args.args
            self.assertEqual(args[0]["To"], "reader@example.org")
            self.assertEqual(len(list(args[0].iter_attachments())), 1)

    def test_ena_dates_and_negative_scope(self):
        class Fake:
            def json(self, url):
                params = parse_qs(urlsplit(url).query)
                assert "offset" not in params and "sortFields" not in params
                assert params["limit"] == ["0"]
                assert "last_updated<2024-01-02" in params["query"][0]
                return []

        self.assertEqual(
            ena_page(Fake(), "2024-01-01", "2024-01-03", "", "daily", CFG),
            ([], "2024-01-02"),
        )
        self.assertFalse(
            eligible(
                "CaM gene family in cabbage\nresequencing chicken populations", CFG
            )
        )
        self.assertFalse(
            eligible(
                "Chromosome 9p syndromes\nGenomic study of families and mouse models",
                CFG,
            )
        )
