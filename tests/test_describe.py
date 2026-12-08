"""A title, a short summary and a reference for each document."""

import os
import tempfile
import unittest

import httpx

os.environ.setdefault("DOCFLOW_DATA_DIR", tempfile.mkdtemp(prefix="docflow-describe-"))

from backend import db, describe
from backend.vectors import close_client
from tests.helpers import shared_app_server

NOTES = "Northwind Field Notes\n\nThe Dublin warehouse code is DUB-14. It ships replacement parts on Tuesdays.\n\nRefunds over 500 pounds need approval."


class DescribeModuleTests(unittest.TestCase):
    def test_title_summary_and_reference_come_from_the_text(self):
        got = describe.describe("handbook.txt", NOTES, loaded="2026-12-08T15:00:00+00:00")
        self.assertEqual(got["title"], "Northwind Field Notes")
        self.assertTrue(got["brief"].startswith("The Dublin warehouse code is DUB-14."))
        self.assertNotIn("Northwind Field Notes", got["brief"])
        self.assertEqual(got["reference"], "handbook.txt, loaded 8 Dec 2026")

    def test_a_markdown_heading_and_the_files_own_title(self):
        self.assertEqual(describe.title_of("a.md", "# Release notes\nText."), "Release notes")
        self.assertEqual(describe.title_of("a.pdf", "Body text only.", "Annual report"), "Annual report")

    def test_without_a_title_the_file_name_is_used(self):
        long_line = "This opening line is a full sentence, so it is not a title, and it is far too long to be one at all, honestly."
        self.assertEqual(describe.title_of("quarterly_report-2026.txt", long_line), "Quarterly report 2026")

    def test_the_summary_is_short(self):
        self.assertLessEqual(len(describe.brief_of("Word " * 400).split()), 46)

    def test_the_reference_prefers_the_web_address_and_names_the_author(self):
        self.assertEqual(describe.reference_of("page.html", "https://example.com/p", "Ann"), "Ann, https://example.com/p")


class DescribeApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.port = shared_app_server().port

    def setUp(self):
        close_client()
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["DOCFLOW_DATA_DIR"] = self.tmp.name
        self.http = httpx.Client(base_url=f"http://127.0.0.1:{self.port}", timeout=60)
        self.kb = self.http.post("/api/knowledge-bases", json={"name": "Notes"}).json()

    def tearDown(self):
        self.http.close()
        close_client()
        self.tmp.cleanup()

    def listed(self):
        return self.http.get(f"/api/knowledge-bases/{self.kb['id']}/documents").json()["documents"]

    def test_an_upload_gets_a_title_summary_and_reference(self):
        reply = self.http.post(f"/api/knowledge-bases/{self.kb['id']}/documents", files={"file": ("handbook.txt", NOTES.encode(), "text/plain")})
        self.assertEqual(reply.status_code, 201, reply.text)
        row = self.listed()[0]
        self.assertEqual(row["title"], "Northwind Field Notes")
        self.assertIn("DUB-14", row["brief"])
        self.assertTrue(row["reference"].startswith("handbook.txt, loaded "))
        self.assertNotIn("excerpt", row)

    def test_a_document_loaded_before_this_is_described_when_listed(self):
        self.http.post(f"/api/knowledge-bases/{self.kb['id']}/documents", files={"file": ("handbook.txt", NOTES.encode(), "text/plain")})
        with db.connection() as conn:
            conn.execute("UPDATE documents SET title = '', brief = '', reference = ''")
        row = self.listed()[0]
        self.assertEqual(row["title"], "Northwind Field Notes")
        self.assertIn("DUB-14", row["brief"])

    def test_an_html_pages_title_is_used(self):
        page = b"<html><head><title>Warehouse guide</title></head><body><p>Parts ship on Tuesdays from Dublin.</p></body></html>"
        self.http.post(f"/api/knowledge-bases/{self.kb['id']}/documents", files={"file": ("page.html", page, "text/html")})
        self.assertEqual(self.listed()[0]["title"], "Warehouse guide")


if __name__ == "__main__":
    unittest.main()
