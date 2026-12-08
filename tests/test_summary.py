"""The first 500 words of each document, and the combined summary kept with a knowledge base."""

import os
import re
import tempfile
import unittest

import httpx

os.environ.setdefault("DOCFLOW_DATA_DIR", tempfile.mkdtemp(prefix="docflow-summary-"))

from backend import db, summary
from backend.chunking import chunk_located
from backend.vectors import close_client
from tests.helpers import shared_app_server


def words(prefix: str, count: int) -> str:
    return " ".join(f"{prefix}{i}" for i in range(count))


def has(text: str, word: str) -> bool:
    return re.search(rf"\b{word}\b", text) is not None


class SummaryModuleTests(unittest.TestCase):
    def test_first_words_stops_at_the_500th_word_and_keeps_paragraphs(self):
        text = words("a", 300) + "\n\n" + words("b", 300)
        cut = summary.first_words(text)
        self.assertEqual(len(cut.split()), 500)
        self.assertIn("\n\n", cut)
        self.assertTrue(has(cut, "b199"))
        self.assertFalse(has(cut, "b200"))

    def test_a_short_document_is_kept_whole(self):
        self.assertEqual(summary.first_words("Just a few words.\r\n\r\n\r\n\r\nThen more."), "Just a few words.\n\nThen more.")

    def test_one_document_is_not_cut(self):
        text, names = summary.combine([("a.txt", summary.first_words(words("a", 800)))])
        self.assertEqual(len(text.split()), 500)
        self.assertEqual(names, ["a.txt"])

    def test_documents_are_joined_oldest_first(self):
        text, names = summary.combine([("a.txt", "First document."), ("b.txt", "Second document."), ("empty.txt", " ")])
        self.assertEqual(text, "First document.\n\nSecond document.")
        self.assertEqual(names, ["a.txt", "b.txt"])

    def test_many_documents_share_the_budget_and_keep_the_newest(self):
        excerpts = [(f"d{i}.txt", summary.first_words(words(f"d{i}w", 600))) for i in range(40)]
        text, names = summary.combine(excerpts)
        self.assertLessEqual(len(text), summary.SUMMARY_CHARS)
        self.assertLessEqual(len(text.split()), 500)
        self.assertEqual(names[-1], "d39.txt")
        self.assertEqual(names, sorted(names, key=lambda name: int(name[1:-4])))
        self.assertLess(len(names), 40)
        for name in names:
            self.assertTrue(has(text, name[:-4] + "w0"))

    def test_the_start_of_a_document_is_rebuilt_from_overlapping_chunks(self):
        original = summary.clean(words("w", 900))
        chunks = [
            {"chunk_index": i, "char_start": first, "char_end": last, "text": piece}
            for i, (piece, first, last) in enumerate(chunk_located(original, 100, 30))
        ]
        self.assertEqual(summary.from_chunks(list(reversed(chunks[:80]))), summary.first_words(original))


class SummaryApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.port = shared_app_server().port

    def setUp(self):
        close_client()
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["DOCFLOW_DATA_DIR"] = self.tmp.name
        self.http = httpx.Client(base_url=f"http://127.0.0.1:{self.port}", timeout=60)
        self.kb = self.http.post("/api/knowledge-bases", json={"name": "Notes", "chunk_size": 200, "chunk_overlap": 40}).json()

    def tearDown(self):
        self.http.close()
        close_client()
        self.tmp.cleanup()

    def upload(self, name: str, text: str) -> dict:
        reply = self.http.post(f"/api/knowledge-bases/{self.kb['id']}/documents", files={"file": (name, text.encode(), "text/plain")})
        self.assertEqual(reply.status_code, 201, reply.text)
        return reply.json()

    def current(self) -> dict:
        return self.http.get(f"/api/knowledge-bases/{self.kb['id']}").json()

    def test_a_new_base_has_no_summary(self):
        self.assertEqual((self.kb["summary"], self.kb["summary_documents"]), ("", []))

    def test_the_summary_is_500_words_or_fewer_and_shared_between_documents(self):
        self.upload("alpha.txt", words("a", 600))
        first = self.current()
        self.assertTrue(has(first["summary"], "a499"))
        self.assertFalse(has(first["summary"], "a500"))
        self.upload("beta.txt", words("b", 600))
        both = self.current()
        self.assertEqual(both["summary_documents"], ["alpha.txt", "beta.txt"])
        self.assertLessEqual(len(both["summary"].split()), 500)
        self.assertTrue(has(both["summary"], "a249"))
        self.assertFalse(has(both["summary"], "a250"))
        self.assertTrue(has(both["summary"], "b249"))
        self.assertLess(both["summary"].index("a0"), both["summary"].index("b0"))

    def test_the_upload_response_does_not_carry_the_excerpt(self):
        self.assertNotIn("excerpt", self.upload("alpha.txt", words("a", 50)))

    def test_deleting_a_document_takes_its_words_out(self):
        first = self.upload("alpha.txt", words("a", 100))
        self.upload("beta.txt", words("b", 100))
        self.assertEqual(self.http.delete(f"/api/knowledge-bases/{self.kb['id']}/documents/{first['id']}").status_code, 204)
        after = self.current()
        self.assertEqual(after["summary_documents"], ["beta.txt"])
        self.assertFalse(has(after["summary"], "a0"))

    def test_lists_leave_the_summary_out(self):
        self.upload("alpha.txt", words("a", 100))
        listed = self.http.get("/api/knowledge-bases").json()
        row = next(item for item in (listed["knowledge_bases"] if isinstance(listed, dict) else listed) if item["id"] == self.kb["id"])
        self.assertNotIn("summary", row)

    def test_documents_loaded_before_summaries_are_picked_up_from_the_index(self):
        self.upload("alpha.txt", words("a", 700))
        wanted = self.current()["summary"]
        with db.connection() as conn:
            conn.execute("UPDATE documents SET excerpt = ''")
            conn.execute("UPDATE knowledge_bases SET summary = '', summary_docs = '[]'")
        rebuilt = self.current()
        self.assertEqual(rebuilt["summary"], wanted)
        self.assertEqual(rebuilt["summary_documents"], ["alpha.txt"])

    def test_the_chunk_preview_accepts_the_summary(self):
        for index in range(30):
            self.upload(f"doc{index}.txt", words(f"d{index}w", 700))
        text = self.current()["summary"]
        self.assertLessEqual(len(text), summary.SUMMARY_CHARS)
        self.assertLessEqual(len(text.split()), 500)
        reply = self.http.post("/api/chunk-preview", json={"text": text, "chunk_size": 800, "chunk_overlap": 120})
        self.assertEqual(reply.status_code, 200, reply.text)


if __name__ == "__main__":
    unittest.main()
