import csv
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from harvest.directory import census, render_directory
from harvest.extract import parse_jats
from harvest.store import Store, link


class DirectoryTests(unittest.TestCase):
    def setUp(self):
        (ROOT / "tmp").mkdir(exist_ok=True)
        temp = TemporaryDirectory(dir=ROOT / "tmp")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = Store(self.root / "data/registry")
        self.addCleanup(self.db.db.close)
        data = self.root / "data"
        data.mkdir()
        (data / "photos.json").write_text("[]")
        (data / "catalog.json").write_text("[]")
        (data / "cohort-reviews.tsv").write_text("id\tdoi\n")
        self.db.put(
            "papers",
            id="article",
            doi="10.2000/test",
            title="Population resequencing of domestic sheep",
        )
        self.project = "PRJEB12345"

    def test_complete_project_counts_and_catalogue(self):
        link(
            self.db,
            "article",
            self.project,
            "archive literature cross-reference",
            "https://example.org",
            "study",
        )
        runs = [
            dict(
                study_accession=self.project,
                run_accession="ERR" + str(i),
                sample_accession=sample,
                library_strategy="WGS",
                scientific_name="Ovis aries",
            )
            for i, sample in enumerate(["SAMEA11", "SAMEA11", "SAMEA22"], 1)
        ]
        runs += [
            dict(runs[0], study_accession="PRJEB99999", sample_accession="SAMEA33"),
            dict(runs[0], library_strategy="RNA-Seq", sample_accession="SAMEA44"),
        ]
        census(
            self.db,
            self.project,
            runs,
            "https://www.ebi.ac.uk/ena/portal/api/filereport?accession=" + self.project,
        )
        render_directory(self.db, self.root)
        rec = json.loads((self.root / "data/datasets/index.json").read_text())[0]
        self.assertEqual((rec["count"], rec["unit"]), (2, "BioSamples"))
        for lang in ["", "zh"]:
            page = (self.root / lang / "index.html").read_text()
            self.assertIn(self.project, page)
            self.assertNotIn("caililab.org", page)
            self.assertNotIn('href="lab.html"', page)
        with (self.root / "data/datasets/articles.tsv").open(encoding="utf-8-sig") as f:
            row = next(csv.DictReader(f, delimiter="\t"))
        self.assertEqual(row["sample_counts"], "2 BioSamples")
        self.assertEqual(row["species"], "Ovis aries")
        self.assertTrue(row["archives"].endswith(self.project))
        # An incomplete recheck removes this automatic dataset from the directory.
        census(self.db, self.project, [], "https://example.org/archive")
        self.assertEqual(render_directory(self.db, self.root), [])

    def test_citation_ids_and_depth_units(self):
        jats = b"""<article><front><article-meta><article-id pub-id-type="doi">10.2000/test</article-id>
        <permissions><license><license-p>CC BY 4.0</license-p></license></permissions></article-meta></front>
        <body><p>PRJEB12345<xref ref-type="bibr">32</xref>.</p><table-wrap id="S1"><table>
        <tr><th>DNA_ID</th><th>Mapping_depth</th><th>Coverage (%)</th></tr>
        <tr><td>A1</td><td>35.7</td><td>97</td></tr><tr><td>Mean</td><td>35.7</td></tr>
        </table></table-wrap></body><back><notes notes-type="data-availability"><title>Data availability</title>
        <p>Data are available upon reasonable request.</p></notes></back></article>"""
        parse_jats(self.db, "article", jats, "https://example.org/xml")
        self.assertEqual(
            [r[0] for r in self.db.db.execute("select project from links")],
            [self.project],
        )
        row = self.db.db.execute(
            "select subject,value,metric from observations where attribute='depth'"
        ).fetchall()
        self.assertEqual([tuple(r) for r in row], [("A1", "35.7", "Mapping_depth")])
        self.assertEqual(
            self.db.get("papers", "article")["availability"],
            "access conditions reported",
        )
