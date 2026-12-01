import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from harvest.context import collection_context, save_places, study_context, point
from harvest.store import Store
from harvest.runner import schedule_snapshot
from harvest.ingest import paper
from search_cohorts import make_query, enumerate_ids


class ContextTests(unittest.TestCase):
    def setUp(self):
        (ROOT / "tmp").mkdir(exist_ok=True)
        t = tempfile.TemporaryDirectory(dir=ROOT / "tmp")
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)
        self.db = Store(self.root / "data/registry")
        self.addCleanup(self.db.db.close)
        self.db.put("projects", id="PRJEB1234")
        self.db.put("papers", id="paper")

    def test_run_dedup_and_coordinates(self):
        row = dict(
            study_accession="PRJEB1234",
            library_strategy="WGS",
            sample_accession="SAMN15",
            country="Kenya",
            lat="0",
            lon="37",
        )
        save_places(
            self.db,
            "PRJEB1234",
            [row, row, dict(row, sample_accession="SAMN16", lat="92")],
        )
        found = {
            r["sample"]: dict(r)
            for r in self.db.db.execute("select * from sampling_places")
        }
        self.assertEqual(len(found), 2)
        self.assertEqual(found["SAMN15"]["latitude"], 0)
        self.assertIsNone(found["SAMN16"]["longitude"])
        save_places(self.db, "PRJEB1234", [row, dict(row, lon="38")])
        self.assertIsNone(
            self.db.db.execute("select latitude from sampling_places").fetchone()[0]
        )
        save_places(
            self.db, "PRJEB1234", [], "https://example.org?fields=country,lat,lon"
        )
        self.assertEqual(
            self.db.db.execute("select count(*) from sampling_places").fetchone()[0], 0
        )
        self.assertIsNone(point("nan", "10"))

    def test_separate_sources_and_parent_groups(self):
        for i, (sample, attr, val, loc) in enumerate(
            [
                ("A", "sire", "P1", "1"),
                ("A", "dam", "P2", "1"),
                ("B", "sire", "P1", "2"),
                ("B", "dam", "P2", "2"),
                ("C", "sire", "P1", "3"),
                ("C", "sire", "P4", "4"),
                ("C", "dam", "P2", "3"),
                ("D", "sire", "D", "5"),
                ("B", "latitude", "45", "2"),
                ("B", "longitude", "10", "3"),
                ("A", "collection locality", "Italy", "1"),
            ]
        ):
            self.db.put(
                "observations",
                id=str(i),
                paper="paper",
                subject=sample,
                source="https://example.org/file",
                attribute=attr,
                value=val,
                locator="Table S1:row " + loc + ":col " + str(i),
            )
        data = study_context(
            collection_context(self.db, self.root),
            dict(id="PRJEB1234", design=["家系"]),
            ["paper"],
        )
        groups = data["pedigree"]
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["children"], ["A", "B"])
        self.assertEqual(
            data["geography"][0]["places"],
            [dict(name="Italy", lat=None, lon=None, n=1)],
        )

    def test_abstract_only_and_resume(self):
        cfg = {"taxon_terms": ["Oryza"]}
        pid = paper(
            self.db,
            dict(
                doi="10.1000/test",
                source="PubMed",
                source_id="4",
                kind="publication",
                title="A history of the valley",
                summary="Whole genome resequencing of Oryza landraces in four populations.",
            ),
            cfg,
        )
        self.assertEqual(self.db.get("papers", pid)["design_field"], "abstract")
        full = make_query("plants", "tiab")
        control = make_query("plants", "ti")
        self.assertIn('"whole genome sequencing"[tiab]', full)
        self.assertIn('"whole genome sequencing"[ti]', control)
        f = self.root / "candidates.tsv"
        f.write_text("pmid\n1\n2\n3\n4\n5\n")
        schedule_snapshot(self.db, f, "2026-12-01", batch_size=2)
        schedule_snapshot(self.db, f, "2026-12-01", batch_size=2)
        get = lambda: [
            n
            for r in self.db.db.execute(
                "select payload from tasks where kind='screen_snapshot'"
            )
            for n in json.loads(r[0])["ids"]
        ]
        first = set(get())
        self.assertEqual(len(first), 4)
        self.db.db.execute("delete from tasks where kind='screen_snapshot'")
        schedule_snapshot(self.db, f, "2026-12-02", batch_size=2)
        self.assertEqual(len(first | set(get())), 5)

    def test_search_page_must_be_complete(self):
        from datetime import date

        with patch(
            "search_cohorts.fetch", return_value=dict(count="3", idlist=["1", "1", "3"])
        ):
            with self.assertRaises(ValueError):
                enumerate_ids("term", date(2018, 1, 1), date(2018, 1, 2), self.root, [])
