"""Asymmetric embedding models (NVIDIA NIM) need `input_type`; ordinary models must not get it."""

import unittest
from unittest import mock

import httpx
from openai import BadRequestError

from backend import openai_compat
from backend.errors import BadRequest

CREDS = {"api_key": "key", "base_url": "https://example.test/v1"}


def bad_request(message):
    request = httpx.Request("POST", "https://example.test/v1/embeddings")
    response = httpx.Response(400, request=request, json={"error": message})
    return BadRequestError(f"Error code: 400 - {message}", response=response, body={"error": message})


class FakeClient:
    """Answers like a NIM endpoint: input_type is required, and must be query or passage."""

    def __init__(self, require_input_type=True, accept_input_type=True):
        self.calls = []
        self.require, self.accept = require_input_type, accept_input_type
        self.embeddings = self

    def create(self, model, input, encoding_format, extra_body=None, **rest):
        self.calls.append({"extra_body": extra_body, **rest})
        given = (extra_body or {}).get("input_type")
        if given and not self.accept:
            raise bad_request("Extra inputs are not permitted: input_type")
        if self.require and not given:
            raise bad_request("'input_type' parameter is required for asymmetric models")
        data = [mock.Mock(index=i, embedding=[0.1, 0.2, 0.3]) for i, _ in enumerate(input)]
        return mock.Mock(data=data)


class InputTypeTests(unittest.TestCase):
    def setUp(self):
        openai_compat._needs_input_type.clear()

    def run_embed(self, client, model, purpose):
        with mock.patch.object(openai_compat, "_client", return_value=client):
            return openai_compat.embed_texts(CREDS, model, ["a", "b"], 3, purpose)

    def test_retries_with_passage_when_the_endpoint_requires_it(self):
        client = FakeClient()
        vectors = self.run_embed(client, "goes-llama-3-2-embed-1b", "document")
        self.assertEqual(len(vectors), 2)
        self.assertEqual([c["extra_body"] for c in client.calls], [None, {"input_type": "passage"}])

    def test_questions_are_sent_as_query(self):
        client = FakeClient()
        self.run_embed(client, "goes-llama-3-2-embed-1b", "query")
        self.assertEqual(client.calls[-1]["extra_body"], {"input_type": "query"})

    def test_the_answer_is_remembered_so_later_calls_do_not_retry(self):
        self.run_embed(FakeClient(), "goes-llama-3-2-embed-1b", "document")
        client = FakeClient()
        self.run_embed(client, "goes-llama-3-2-embed-1b", "document")
        self.assertEqual(len(client.calls), 1)
        self.assertEqual(client.calls[0]["extra_body"], {"input_type": "passage"})

    def test_names_that_look_asymmetric_send_it_first_time(self):
        client = FakeClient()
        self.run_embed(client, "goes-llama-3-2-embedqa-1b", "document")
        self.assertEqual(len(client.calls), 1)
        self.assertEqual(client.calls[0]["extra_body"], {"input_type": "passage"})

    def test_ordinary_models_never_get_it(self):
        client = FakeClient(require_input_type=False)
        self.run_embed(client, "text-embedding-3-small", "document")
        self.assertEqual([c["extra_body"] for c in client.calls], [None])

    def test_an_endpoint_that_rejects_it_is_not_retried_forever(self):
        client = FakeClient(require_input_type=True, accept_input_type=False)
        with self.assertRaises(BadRequest):
            self.run_embed(client, "goes-llama-3-2-embedqa-1b", "document")
        self.assertEqual(len(client.calls), 1)

    def test_other_errors_are_reported_unchanged(self):
        class Broken(FakeClient):
            def create(self, **kwargs):
                raise bad_request("model not found")

        with self.assertRaisesRegex(BadRequest, "model not found"):
            self.run_embed(Broken(), "text-embedding-3-small", "document")


if __name__ == "__main__":
    unittest.main()
