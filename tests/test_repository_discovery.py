import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from harvest.context import section
from harvest.directory import genus_groups
from search_deposits import collect, query, relations


class RepositoryDiscoveryTests(unittest.TestCase):
    def test_queries_include_description_and_relation_is_only_a_candidate(self):
        q = query("invertebrates", 2026)
        self.assertIn("titles.title:", q)
        self.assertIn("descriptions.description:", q)
        links = [
            dict(
                relationType="IsCitedBy",
                relatedIdentifierType="DOI",
                relatedIdentifier="10.1000/Paper",
            ),
            dict(
                relationType="IsSupplementTo",
                relatedIdentifierType="DOI",
                relatedIdentifier="10.1000/paper",
            ),
            dict(
                relationType="IsVersionOf",
                relatedIdentifierType="DOI",
                relatedIdentifier="10.1000/older",
            ),
        ]
        self.assertEqual(relations({"relatedIdentifiers": links}), ["10.1000/paper"])

    def test_cursor_loop_is_detected(self):
        url = "https://api.datacite.org/dois?page=1"
        client = Mock()
        client.json.return_value = {"data": [], "links": {"next": url}}
        root = Path(__file__).resolve().parents[1] / "tmp"
        root.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            with self.assertRaises(ValueError):
                list(collect(client, url, Path(tmp)))

    def test_new_taxa_and_map_withdrawal(self):
        self.assertEqual(
            genus_groups([{"taxon": "Satyrium semiluna", "group": "昆虫"}])["Satyrium"],
            "昆虫",
        )
        self.assertNotIn(
            "Satyrium",
            genus_groups(
                [
                    {"taxon": "Satyrium semiluna", "group": "昆虫"},
                    {"taxon": "Satyrium spp.", "group": "植物"},
                ]
            ),
        )
        self.assertEqual(
            section(
                None,
                {"context": {"geography": [{"places": [{"lat": 31, "lon": 120}]}]}},
            ),
            "",
        )
