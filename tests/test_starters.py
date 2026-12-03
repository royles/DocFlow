"""Starter questions for a new chat: parsing, caching per summary and LLM, and who may read them."""

import os
import tempfile
import unittest
from unittest import mock

import httpx

os.environ.setdefault("DOCFLOW_DATA_DIR", tempfile.mkdtemp(prefix="docflow-starters-"))

from backend import db, starters
from backend.vectors import close_client
from tests import fake_openai
from tests.helpers import Server, shared_app_server

MODELS = {
    "openai": {"base_url": "", "api_key": "sk-test"},
    "llm": {"provider": "openai", "model": "fake-chat"},
    "embedding": {"provider": "local", "model": "", "dimensions": 384},
    "rerank": {"provider": "none"},
    "judge": {"provider": "none", "model": ""},
}


class ParseTests(unittest.TestCase):
    def test_a_json_array_of_strings(self):
        reply = 'Here you go: ["What is the leave policy?", "How are expenses claimed?"]'
        self.assertEqual(starters.parse(reply), ["What is the leave policy?", "How are expenses claimed?"])

    def test_one_question_per_line_is_accepted(self):
        reply = "1. How many days of leave?\n- Who approves expenses?\nNot a question."
        self.assertEqual(starters.parse(reply), ["How many days of leave?", "Who approves expenses?"])

    def test_duplicates_and_non_questions_are_dropped_and_the_count_is_capped(self):
        reply = '["A?", "a?", "B", "C?", "D?", "E?", "F?", "G?"]'
        self.assertEqual(starters.parse(reply), ["A?", "C?", "D?", "E?", "F?"])

    def test_objects_with_a_question_field_are_read(self):
        self.assertEqual(starters.parse('[{"question": "Who signs off leave?"}]'), ["Who signs off leave?"])


class CacheTests(unittest.TestCase):
    def setUp(self):
        self.cfg = {
            "llm": {"provider": "openai", "model": "m1"},
            "openai": {"api_key": "sk-test"},
            "bedrock": {"access_key_id": "", "secret_access_key": "", "session_token": ""},
        }

    def row(self, summary="Leave policy text.", **extra):
        return {"id": "kb-1", "summary": summary, "starters": "[]", "starters_key": "", **extra}

    def test_no_summary_means_no_questions_and_no_model_call(self):
        with mock.patch.object(starters.models, "generate") as generate:
            reply = starters.for_knowledge_base(self.row(summary=" "))
        generate.assert_not_called()
        self.assertEqual(reply["questions"], [])

    def test_without_an_llm_nothing_is_suggested(self):
        with mock.patch.object(starters.model_settings, "load", return_value={"llm": {"provider": "none", "model": ""}}):
            reply = starters.for_knowledge_base(self.row())
        self.assertEqual((reply["questions"], reply["reason"]), ([], "No LLM is configured."))

    def test_the_cache_is_used_while_the_summary_and_llm_are_unchanged(self):
        with mock.patch.object(starters.model_settings, "load", return_value=self.cfg), mock.patch.object(
            starters.models, "generate", return_value='["Q?"]'
        ) as generate, mock.patch.object(starters.db, "set_starters") as save:
            first = starters.for_knowledge_base(self.row())
            saved = save.call_args.args
            cached = self.row(starters=saved[1], starters_key=saved[2])
            second = starters.for_knowledge_base(cached)
        self.assertEqual(first["questions"], ["Q?"])
        self.assertEqual(second["questions"], ["Q?"])
        self.assertEqual(generate.call_count, 1)

    def test_a_changed_summary_or_model_asks_again(self):
        key = starters.cache_key("Leave policy text.", self.cfg)
        self.assertNotEqual(key, starters.cache_key("Expenses text.", self.cfg))
        self.assertNotEqual(key, starters.cache_key("Leave policy text.", {"llm": {"provider": "openai", "model": "m2"}}))

    def test_a_failed_call_is_reported_and_not_cached(self):
        with mock.patch.object(starters.model_settings, "load", return_value=self.cfg), mock.patch.object(
            starters.models, "generate", side_effect=RuntimeError("model down for sk-test")
        ), mock.patch.object(starters.db, "set_starters") as save:
            reply = starters.for_knowledge_base(self.row())
        save.assert_not_called()
        self.assertEqual(reply["questions"], [])
        self.assertIn("model down", reply["reason"])
        self.assertNotIn("sk-test", reply["reason"])


class StarterApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.port = shared_app_server().port
        cls.tmp = tempfile.TemporaryDirectory()
        os.environ["DOCFLOW_DATA_DIR"] = cls.tmp.name
        cls.fake = Server(fake_openai.app).start()
        models = {**MODELS, "openai": {"base_url": cls.fake.url + "/v1", "api_key": "sk-test"}}
        http = httpx.Client(base_url=f"http://127.0.0.1:{cls.port}", timeout=60)
        assert http.put("/api/models", json=models).status_code == 200
        http.close()

    @classmethod
    def tearDownClass(cls):
        cls.fake.stop()
        close_client()
        cls.tmp.cleanup()

    def setUp(self):
        close_client()
        self.http = httpx.Client(base_url=f"http://127.0.0.1:{self.port}", timeout=60)
        self.kb = self.http.post("/api/knowledge-bases", json={"name": "Policies", "chunk_size": 300, "chunk_overlap": 0}).json()
        fake_openai.calls.clear()
        fake_openai.judge_replies.pop("starters", None)

    def tearDown(self):
        self.http.close()

    def load(self, text="Annual leave is 25 days. Expenses need receipts."):
        reply = self.http.post(f"/api/knowledge-bases/{self.kb['id']}/documents", files={"file": ("policy.txt", text.encode())})
        self.assertEqual(reply.status_code, 201, reply.text)

    def starter_calls(self):
        return [call for call in fake_openai.calls if "reader might ask" in call["body"]["messages"][0]["content"]]

    def test_no_documents_means_no_questions(self):
        reply = self.http.get(f"/api/knowledge-bases/{self.kb['id']}/starters")
        self.assertEqual(reply.json()["questions"], [])
        self.assertEqual(self.starter_calls(), [])

    def test_questions_come_from_the_saved_summary_and_are_cached(self):
        self.load()
        first = self.http.get(f"/api/knowledge-bases/{self.kb['id']}/starters").json()
        second = self.http.get(f"/api/knowledge-bases/{self.kb['id']}/starters").json()
        self.assertEqual(len(first["questions"]), 5)
        self.assertEqual(first["questions"][:2], ["What is the leave policy?", "How are expenses claimed?"])
        self.assertEqual(second["questions"], first["questions"])
        self.assertEqual(len(self.starter_calls()), 1)
        self.assertIn("Annual leave is 25 days", self.starter_calls()[0]["body"]["messages"][0]["content"])

    def test_loading_another_document_asks_again(self):
        self.load()
        self.http.get(f"/api/knowledge-bases/{self.kb['id']}/starters")
        self.load("Remote work is allowed three days a week.")
        self.http.get(f"/api/knowledge-bases/{self.kb['id']}/starters")
        self.assertEqual(len(self.starter_calls()), 2)

    def test_the_chat_request_only_sees_the_starters_it_is_given(self):
        self.load()
        self.assertEqual(self.http.get("/api/knowledge-bases").status_code, 200)
        listed = self.http.get("/api/knowledge-bases").json()
        rows = listed["knowledge_bases"] if isinstance(listed, dict) else listed
        self.assertTrue(all("starters" not in row and "summary" not in row for row in rows))
        self.assertNotIn("starters", self.http.get(f"/api/knowledge-bases/{self.kb['id']}").json())


if __name__ == "__main__":
    unittest.main()
