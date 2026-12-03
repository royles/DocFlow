"""Deployments made before the RAGFlow to DocFlow rename keep their data and settings."""

import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("DOCFLOW_DATA_DIR", tempfile.mkdtemp(prefix="docflow-import-"))

from backend import db, settings


class LegacyEnvironmentTests(unittest.TestCase):
    def test_a_ragflow_variable_is_adopted_under_its_docflow_name(self):
        with mock.patch.dict(os.environ, {"RAGFLOW_MAX_CHUNKS": "42"}, clear=False):
            os.environ.pop("DOCFLOW_MAX_CHUNKS", None)
            self.assertIn("DOCFLOW_MAX_CHUNKS", settings.adopt_legacy_env())
            self.assertEqual(os.environ["DOCFLOW_MAX_CHUNKS"], "42")

    def test_the_docflow_name_wins_when_both_are_set(self):
        with mock.patch.dict(os.environ, {"RAGFLOW_MAX_CHUNKS": "42", "DOCFLOW_MAX_CHUNKS": "7"}, clear=False):
            self.assertNotIn("DOCFLOW_MAX_CHUNKS", settings.adopt_legacy_env())
            self.assertEqual(os.environ["DOCFLOW_MAX_CHUNKS"], "7")


class LegacyDatabaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.previous = os.environ.get("DOCFLOW_DATA_DIR")
        os.environ["DOCFLOW_DATA_DIR"] = self.tmp.name

    def tearDown(self):
        os.environ["DOCFLOW_DATA_DIR"] = self.previous
        self.tmp.cleanup()

    def test_ragflow_db_is_renamed_and_its_data_kept(self):
        legacy = Path(self.tmp.name) / "ragflow.db"
        with sqlite3.connect(legacy) as conn:
            conn.execute("CREATE TABLE marker (value TEXT)")
            conn.execute("INSERT INTO marker VALUES ('kept')")
        db.list_kbs()
        self.assertFalse(legacy.exists())
        with sqlite3.connect(Path(self.tmp.name) / "docflow.db") as conn:
            self.assertEqual(conn.execute("SELECT value FROM marker").fetchone()[0], "kept")

    def test_an_existing_docflow_db_is_never_replaced(self):
        folder = Path(self.tmp.name)
        with sqlite3.connect(folder / "docflow.db") as conn:
            conn.execute("CREATE TABLE marker (value TEXT)")
        sqlite3.connect(folder / "ragflow.db").close()
        db.list_kbs()
        self.assertTrue((folder / "ragflow.db").exists())
        with sqlite3.connect(folder / "docflow.db") as conn:
            self.assertIsNotNone(conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'marker'").fetchone())


if __name__ == "__main__":
    unittest.main()
