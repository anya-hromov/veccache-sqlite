import io
import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from veccache import (
    DEFAULT_DIM,
    Cache,
    check_dim,
    content_hash,
    embed,
    main,
    normalize_text,
)


class HashTests(unittest.TestCase):
    def test_normalization_collapses_whitespace_and_case(self):
        self.assertEqual(normalize_text("  Nightly\tBuild  "), "nightly build")

    def test_hash_is_stable_across_cosmetic_edits(self):
        self.assertEqual(content_hash("Nightly  Build"), content_hash(" nightly build "))

    def test_hash_changes_with_content(self):
        self.assertNotEqual(content_hash("log archive"), content_hash("log archives"))


class EmbedTests(unittest.TestCase):
    def test_vectors_are_deterministic(self):
        self.assertEqual(embed("log archive", 8), embed("log archive", 8))

    def test_dimension_is_respected(self):
        self.assertEqual(len(embed("log archive", 24)), 24)

    def test_dimension_bounds(self):
        with self.assertRaises(ValueError):
            check_dim(1)


class CacheTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / "cache.db"
        self.cache = Cache(self.db, dim=8)
        self.addCleanup(self.cache.close)

    def test_put_then_get_increments_hits(self):
        stored = self.cache.put("rotated archive listing")
        found = self.cache.get("Rotated   archive listing")
        self.assertIsNotNone(found)
        self.assertEqual(found.content_hash, stored.content_hash)
        self.assertEqual(found.hits, 1)

    def test_get_missing_returns_none(self):
        self.assertIsNone(self.cache.get("never stored"))

    def test_put_refreshes_hits(self):
        self.cache.put("one")
        self.cache.get("one")
        refreshed = self.cache.put("one")
        self.assertEqual(refreshed.hits, 0)

    def test_stats_report_entries_and_models(self):
        self.cache.put("one")
        self.cache.put("two")
        stats = self.cache.stats()
        self.assertEqual(stats["entries"], 2)
        self.assertEqual(stats["avg_dim"], 8.0)
        self.assertEqual(stats["models"], ["local-hash-v1"])

    def test_purge_removes_old_rows(self):
        self.cache.put("stale")
        with sqlite3.connect(self.db) as conn:
            conn.execute("UPDATE vectors SET created_at = '2001-01-01T00:00:00+00:00'")
        self.assertEqual(self.cache.purge(30), 1)
        self.assertIsNone(self.cache.get("stale"))


class CliTests(unittest.TestCase):
    def test_get_miss_then_hit(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "cache.db")
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                self.assertEqual(main(["--db", db, "get", "log digest"]), 0)
                self.assertEqual(main(["--db", db, "get", "Log   digest"]), 0)
            lines = buffer.getvalue().strip().splitlines()
            self.assertTrue(lines[0].startswith("miss"))
            self.assertTrue(lines[1].startswith("hit"))

    def test_json_payload_shape(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "cache.db")
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                self.assertEqual(main(["--db", db, "get", "log digest", "--json"]), 0)
            payload = json.loads(buffer.getvalue())
            self.assertFalse(payload["hit"])
            self.assertEqual(payload["dim"], DEFAULT_DIM)
            self.assertEqual(len(payload["vector"]), DEFAULT_DIM)

    def test_purge_command_reports_removals(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "cache.db")
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                self.assertEqual(main(["--db", db, "purge", "--older-than", "7"]), 0)
            self.assertIn("removed 0 entries", buffer.getvalue())


if __name__ == "__main__":
    unittest.main()
