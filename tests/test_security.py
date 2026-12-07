"""Sign-in, roles per surface, personal tokens, the MCP OAuth flow, and answer ownership."""

import asyncio
from contextlib import closing
import base64
import hashlib
import json
import os
import re
import secrets
import tempfile
import unittest
from unittest import mock
from urllib.parse import parse_qs, urlparse

import httpx

os.environ.setdefault("DOCFLOW_DATA_DIR", tempfile.mkdtemp(prefix="docflow-test-"))

from backend import security
from backend.security import routes, store
from backend.vectors import close_client
from tests import fake_openai
from tests.helpers import Server, shared_app_server

PASSWORD = "correct horse battery"


def make_user(name, roles):
    if store.get_user(name) is None:
        store.create_user(name, PASSWORD, roles)


class SecuredAppTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        close_client()
        cls.tmp = tempfile.TemporaryDirectory()
        cls.saved_dir = os.environ.get("DOCFLOW_DATA_DIR")
        os.environ["DOCFLOW_DATA_DIR"] = cls.tmp.name
        os.environ["DOCFLOW_AUTH"] = "on"
        cls.app = shared_app_server()
        cls.fake = Server(fake_openai.app).start()
        make_user("boss", ["admin", "ux", "api", "mcp"])
        make_user("chris-royles", ["ux", "api", "mcp"])
        make_user("viewer", ["ux"])
        make_user("robot", ["api"])
        make_user("dana", ["ux", "mcp"])
        with closing(cls.login("boss")) as admin:
            models = {
                "openai": {"base_url": cls.fake.url + "/v1", "api_key": "sk-test"},
                "llm": {"provider": "openai", "model": "fake-chat"},
                "embedding": {"provider": "openai", "model": "fake-embed", "dimensions": 384},
                "rerank": {"provider": "none"},
                "judge": {"provider": "none", "model": ""},
            }
            assert admin.put("/api/models", json=models).status_code == 200
            cls.kb = admin.post("/api/knowledge-bases", json={"name": "Handbook", "chunk_size": 100, "chunk_overlap": 0, "visibility": "public"}).json()
            assert admin.post(f"/api/knowledge-bases/{cls.kb['id']}/sample").status_code < 300

    @classmethod
    def tearDownClass(cls):
        os.environ["DOCFLOW_AUTH"] = "off"
        cls.fake.stop()
        close_client()
        if cls.saved_dir is not None:
            os.environ["DOCFLOW_DATA_DIR"] = cls.saved_dir
        cls.tmp.cleanup()

    def client(self):
        return httpx.Client(base_url=self.app.url, timeout=60, follow_redirects=False)

    @classmethod
    def login(cls, name):
        http = httpx.Client(base_url=cls.app.url, timeout=60, follow_redirects=False)
        reply = http.post("/api/auth/login", json={"username": name, "password": PASSWORD})
        assert reply.status_code == 200, reply.text
        http.headers["X-CSRF-Token"] = reply.json()["csrf"]
        return http

    def token(self, name, audience):
        with closing(self.login(name)) as http:
            reply = http.post("/api/auth/tokens", json={"name": "test", "audience": audience})
            self.assertEqual(reply.status_code, 201, reply.text)
            return reply.json()["token"]

    # --- UX ----------------------------------------------------------------------------------

    def test_api_needs_sign_in(self):
        with self.client() as http:
            self.assertEqual(http.get("/api/health").status_code, 200)
            self.assertEqual(http.get("/api/knowledge-bases").status_code, 401)
            self.assertEqual(http.get("/api/auth/session").json()["user"], None)

    def test_docs_offer_authorize_and_work_with_a_session(self):
        with self.client() as http:
            docs = http.get("/docs")
            self.assertEqual(docs.status_code, 200)
            self.assertIn("X-CSRF-Token", docs.text)
            schema = http.get("/openapi.json").json()
            self.assertEqual(schema["components"]["securitySchemes"]["BearerToken"]["scheme"], "bearer")
            self.assertEqual(schema["paths"]["/api/knowledge-bases"]["get"]["security"], [{"BearerToken": []}])
            self.assertNotIn("security", schema["paths"]["/api/health"]["get"])
        with closing(self.login("boss")) as admin:
            self.assertEqual(admin.get("/api/knowledge-bases").status_code, 200)

    def test_password_sign_in_session_and_csrf(self):
        with self.client() as http:
            wrong = http.post("/api/auth/login", json={"username": "viewer", "password": "nope-nope-nope"})
            self.assertEqual(wrong.status_code, 400)
        http = self.login("viewer")
        cookie = next(c for c in http.cookies.jar if c.name == "docflow_session")
        self.assertTrue(cookie.has_nonstandard_attr("HttpOnly"))
        self.assertEqual(http.get("/api/auth/session").json()["user"]["username"], "viewer")
        self.assertEqual(http.get("/api/knowledge-bases").status_code, 200)
        search = f"/api/knowledge-bases/{self.kb['id']}/search"
        no_csrf = http.post(search, json={"question": "Dublin"}, headers={"X-CSRF-Token": ""})
        self.assertEqual(no_csrf.status_code, 403)
        self.assertEqual(http.post(search, json={"question": "Dublin"}).status_code, 200)
        http.post("/api/auth/logout")
        self.assertEqual(http.get("/api/knowledge-bases").status_code, 401)

    def test_roles_decide_the_surface_and_admin_pages(self):
        with self.client() as http:
            self.assertEqual(http.post("/api/auth/login", json={"username": "robot", "password": PASSWORD}).status_code, 403)
        with closing(self.login("viewer")) as http:
            self.assertEqual(http.put("/api/models", json={}).status_code, 403)
            self.assertEqual(http.post(f"/api/knowledge-bases/{self.kb['id']}/documents/google-drive", json={}).status_code, 403)
            self.assertEqual(http.get("/api/audit").status_code, 403)
            self.assertEqual(http.get("/api/auth/users").status_code, 403)
            self.assertEqual(http.post("/api/auth/tokens", json={"audience": ["mcp"]}).status_code, 403)
        with closing(self.login("boss")) as http:
            self.assertEqual(http.get("/api/auth/users").status_code, 200)
            self.assertEqual(http.patch("/api/auth/users/boss", json={"roles": ["ux"]}).status_code, 400)

    def test_answers_and_chats_belong_to_the_user_who_asked(self):
        chats = f"/api/knowledge-bases/{self.kb['id']}/conversations"
        with closing(self.login("chris-royles")) as mine:
            answer = mine.post(f"/api/knowledge-bases/{self.kb['id']}/ask", json={"question": "Dublin code?", "source": "ui"}).json()
            chat = answer["conversation_id"]
            self.assertIn(chat, [c["id"] for c in mine.get(chats).json()["conversations"]])
        with closing(self.login("viewer")) as other:
            self.assertEqual(other.get(f"/api/interactions/{answer['interaction_id']}").status_code, 404)
            self.assertEqual(other.post(f"/api/interactions/{answer['interaction_id']}/feedback", json={"rating": "up"}).status_code, 404)
            self.assertNotIn(chat, [c["id"] for c in other.get(chats).json()["conversations"]])
            self.assertEqual(other.get(f"/api/conversations/{chat}").status_code, 404)
            self.assertEqual(other.delete(f"/api/conversations/{chat}").status_code, 404)
            follow_up = {"question": "And Cork?", "source": "ui", "conversation_id": chat}
            self.assertEqual(other.post(f"/api/knowledge-bases/{self.kb['id']}/ask", json=follow_up).status_code, 404)
        with closing(self.login("boss")) as admin:
            self.assertEqual(admin.get(f"/api/interactions/{answer['interaction_id']}").json()["username"], "chris-royles")

    # --- ownership -------------------------------------------------------------------------

    def make_kb(self, http, name, visibility=None):
        body = {"name": name, "chunk_size": 100, "chunk_overlap": 0}
        if visibility:
            body["visibility"] = visibility
        reply = http.post("/api/knowledge-bases", json=body)
        self.assertEqual(reply.status_code, 201, reply.text)
        return reply.json()

    def test_users_see_only_their_own_and_public_knowledge_bases(self):
        with closing(self.login("chris-royles")) as chris, closing(self.login("viewer")) as viewer, closing(self.login("boss")) as boss:
            mine = self.make_kb(chris, "Chris notes")
            self.assertEqual((mine["owner"], mine["visibility"], mine["can_edit"]), ("chris-royles", "private", True))
            path = f"/api/knowledge-bases/{mine['id']}"
            self.assertNotIn(mine["id"], [kb["id"] for kb in viewer.get("/api/knowledge-bases").json()["knowledge_bases"]])
            for reply in (
                viewer.get(path),
                viewer.get(f"{path}/documents"),
                viewer.post(f"{path}/ask", json={"question": "Anything?"}),
                viewer.post(f"{path}/search", json={"question": "Anything?"}),
                viewer.patch(path, json={"name": "Taken"}),
                viewer.delete(path),
                viewer.post(f"{path}/documents/text", json={"text": "Planted"}),
            ):
                self.assertEqual(reply.status_code, 404, reply.text)
            listed = {kb["id"]: kb for kb in boss.get("/api/knowledge-bases").json()["knowledge_bases"]}
            self.assertTrue(listed[mine["id"]]["can_edit"])
            self.assertEqual(boss.patch(path, json={"description": "Checked by an admin"}).status_code, 200)

    def test_public_knowledge_bases_are_used_by_all_and_changed_by_the_owner(self):
        with closing(self.login("chris-royles")) as chris, closing(self.login("viewer")) as viewer, closing(self.login("boss")) as boss:
            shared = self.make_kb(chris, "Chris shared")
            path = f"/api/knowledge-bases/{shared['id']}"
            self.assertEqual(chris.patch(path, json={"visibility": "public"}).json()["visibility"], "public")
            seen = viewer.get(path).json()
            self.assertFalse(seen["can_edit"])
            self.assertEqual(viewer.post(f"{path}/ask", json={"question": "Anything?"}).status_code, 200)
            for reply in (
                viewer.patch(path, json={"name": "Taken"}),
                viewer.delete(path),
                viewer.post(f"{path}/documents/text", json={"text": "Planted"}),
                viewer.post(f"{path}/sample"),
            ):
                self.assertEqual(reply.status_code, 403, reply.text)
            self.assertEqual(chris.patch(path, json={"owner": "viewer"}).status_code, 403)
            self.assertEqual(boss.patch(path, json={"owner": "nobody-here"}).status_code, 400)
            self.assertEqual(boss.patch(path, json={"owner": "viewer"}).json()["owner"], "viewer")
            self.assertTrue(viewer.get(path).json()["can_edit"])
            self.assertFalse(chris.get(path).json()["can_edit"])

    def test_mcp_sees_the_same_knowledge_bases_as_the_user(self):
        with closing(self.login("chris-royles")) as chris:
            private = self.make_kb(chris, "Chris private for MCP")
        token = self.token("dana", ["mcp"])
        listed = asyncio.run(self.call_mcp(token, "list_knowledge_bases", {}))
        names = [kb["name"] for kb in json.loads(listed.content[0].text)["knowledge_bases"]]
        self.assertIn("Handbook", names)
        self.assertNotIn(private["name"], names)
        asked = asyncio.run(self.call_mcp(token, "ask_knowledge_base", {"knowledge_base": private["id"], "question": "Anything?"}))
        self.assertTrue(asked.is_error)
        self.assertIn("No knowledge base named", asked.content[0].text)

    def test_the_store_applies_the_same_rules(self):
        from backend import db
        from backend.errors import Forbidden

        with closing(self.login("chris-royles")) as chris:
            private = self.make_kb(chris, "Chris store check")
        token = security.set_current(security.Principal("viewer", frozenset({"ux"}), "ux", "session"))
        try:
            self.assertIsNone(db.get_kb(private["id"]))
            self.assertNotIn(private["id"], [kb["id"] for kb in db.list_kbs()])
            self.assertIsNotNone(db.get_kb(self.kb["id"]))
            with self.assertRaises(Forbidden):
                db.update_kb(self.kb["id"], {"name": "Renamed by someone else"})
            with self.assertRaises(Forbidden):
                db.delete_kb(self.kb["id"])
            with self.assertRaises(Forbidden):
                db.insert_document({"id": "x", "kb_id": self.kb["id"], "filename": "x.txt", "byte_size": 1, "chunk_count": 0, "created_at": "now"})
        finally:
            security.reset_current(token)

    def test_google_drive_imports_are_for_admins_only(self):
        with closing(self.login("chris-royles")) as chris:
            mine = self.make_kb(chris, "Chris drive")
            reply = chris.post(f"/api/knowledge-bases/{mine['id']}/documents/url", json={"url": "https://docs.google.com/document/d/abcdefghijklmnop/edit"})
            self.assertIn("Only an admin can import from Google Drive", reply.text)

    # --- REST API ----------------------------------------------------------------------------

    def test_api_tokens_are_scoped_to_their_audience(self):
        api_token = self.token("chris-royles", ["api"])
        with self.client() as http:
            ok = http.get("/api/knowledge-bases", headers={"Authorization": f"Bearer {api_token}"})
            self.assertEqual(ok.status_code, 200)
            bad = http.get("/api/knowledge-bases", headers={"Authorization": "Bearer df_pat_nonsense"})
            self.assertEqual(bad.status_code, 401)
            self.assertIn('error="invalid_token"', bad.headers["www-authenticate"])
            on_mcp = http.post("/mcp", headers={"Authorization": f"Bearer {api_token}"}, json={})
            self.assertEqual(on_mcp.status_code, 401)

    # --- MCP ---------------------------------------------------------------------------------

    def test_mcp_needs_a_bearer_token_and_points_to_the_metadata(self):
        with self.client() as http:
            reply = http.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"})
            self.assertEqual(reply.status_code, 401)
            self.assertIn("resource_metadata=", reply.headers["www-authenticate"])
            self.assertIn("/.well-known/oauth-protected-resource/mcp", reply.headers["www-authenticate"])
        with closing(self.login("viewer")) as viewer:
            self.assertEqual(viewer.post("/mcp", json={}).status_code, 401)

    def test_mcp_identity_reaches_the_tools(self):
        token = self.token("chris-royles", ["mcp"])
        result = asyncio.run(self.call_mcp(token, "ask_knowledge_base", {"knowledge_base": "Handbook", "question": "Dublin warehouse code?"}))
        self.assertFalse(result.is_error, result)
        interaction = json.loads(result.content[0].text)["interaction_id"]
        with closing(self.login("boss")) as admin:
            item = admin.get(f"/api/interactions/{interaction}").json()
            self.assertEqual((item["username"], item["source"]), ("chris-royles", "mcp"))
        with closing(self.login("viewer")) as other:
            self.assertEqual(other.get(f"/api/interactions/{interaction}").status_code, 404)

    async def call_mcp(self, token, tool, arguments):
        from mcp import ClientSession
        from mcp.client.streamable_http import streamable_http_client

        client = httpx.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=60)
        async with client, streamable_http_client(f"{self.app.url}/mcp", http_client=client) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                return await session.call_tool(tool, arguments)

    def test_oauth_flow_for_mcp_clients(self):
        with self.client() as http:
            resource = http.get("/.well-known/oauth-protected-resource/mcp").json()
            self.assertTrue(resource["resource"].endswith("/mcp"))
            meta = http.get("/.well-known/oauth-authorization-server").json()
            self.assertEqual(meta["code_challenge_methods_supported"], ["S256"])
            self.assertEqual(
                http.post("/oauth/register", json={"redirect_uris": ["javascript:alert(1)"]}).json()["error"], "invalid_redirect_uri"
            )
            client = http.post("/oauth/register", json={"client_name": "Test agent", "redirect_uris": ["http://127.0.0.1:9/cb"]}).json()
            verifier = secrets.token_urlsafe(48)
            challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
            params = {
                "response_type": "code", "client_id": client["client_id"], "redirect_uri": "http://127.0.0.1:9/cb", "state": "xyz",
                "code_challenge": challenge, "code_challenge_method": "S256", "resource": resource["resource"],
            }
            page = http.get("/oauth/authorize", params=params)
            self.assertEqual(page.status_code, 200)
            self.assertIn("Test agent", page.text)
            self.assertEqual(http.get("/oauth/authorize", params={**params, "redirect_uri": "https://evil.example/cb"}).status_code, 400)
            no_role = http.post("/oauth/authorize", data={**params, "username": "viewer", "password": PASSWORD, "action": "allow"})
            self.assertIn("does not have the mcp role", no_role.text)
            allowed = http.post("/oauth/authorize", data={**params, "username": "chris-royles", "password": PASSWORD, "action": "allow"})
            self.assertEqual(allowed.status_code, 303)
            query = parse_qs(urlparse(allowed.headers["location"]).query)
            self.assertEqual(query["state"], ["xyz"])
            exchange = {
                "grant_type": "authorization_code", "code": query["code"][0], "redirect_uri": "http://127.0.0.1:9/cb",
                "client_id": client["client_id"], "resource": resource["resource"],
            }
            self.assertEqual(http.post("/oauth/token", data={**exchange, "code_verifier": "x" * 43}).json()["error"], "invalid_grant")
            allowed = http.post("/oauth/authorize", data={**params, "username": "chris-royles", "password": PASSWORD, "action": "allow"})
            exchange["code"] = parse_qs(urlparse(allowed.headers["location"]).query)["code"][0]
            tokens = http.post("/oauth/token", data={**exchange, "code_verifier": verifier}).json()
            self.assertEqual(tokens["token_type"], "Bearer")
            on_api = http.get("/api/knowledge-bases", headers={"Authorization": f"Bearer {tokens['access_token']}"})
            self.assertEqual(on_api.status_code, 401)
            refreshed = http.post("/oauth/token", data={
                "grant_type": "refresh_token", "refresh_token": tokens["refresh_token"], "client_id": client["client_id"],
            }).json()
            self.assertIn("access_token", refreshed)
        result = asyncio.run(self.call_mcp(refreshed["access_token"], "list_knowledge_bases", {}))
        self.assertFalse(result.is_error)

    def test_admins_make_tokens_for_service_accounts(self):
        with closing(self.login("boss")) as admin:
            made = admin.post("/api/auth/tokens", json={"username": "robot", "audience": ["api"]})
            self.assertEqual(made.status_code, 201, made.text)
            self.assertEqual(admin.post("/api/auth/tokens", json={"username": "robot", "audience": ["mcp"]}).status_code, 403)
        with self.client() as http:
            reply = http.get("/api/knowledge-bases", headers={"Authorization": f"Bearer {made.json()['token']}"})
            self.assertEqual(reply.status_code, 200)

    def test_revoked_tokens_stop_working(self):
        token = self.token("chris-royles", ["api"])
        with closing(self.login("chris-royles")) as http:
            mine = [t for t in http.get("/api/auth/tokens").json()["tokens"] if t["audience"] == ["api"]]
            for item in mine:
                self.assertEqual(http.delete(f"/api/auth/tokens/{item['id']}").status_code, 204)
        with self.client() as http:
            self.assertEqual(http.get("/api/knowledge-bases", headers={"Authorization": f"Bearer {token}"}).status_code, 401)


class BootstrapTests(unittest.TestCase):
    def test_first_start_creates_an_admin(self):
        folder = tempfile.mkdtemp(prefix="docflow-boot-")
        with mock.patch.dict(os.environ, {"DOCFLOW_DATA_DIR": folder, "DOCFLOW_AUTH": "on", "DOCFLOW_ADMIN_PASSWORD": PASSWORD}):
            security.bootstrap()
            user = store.authenticate("admin", PASSWORD)
            self.assertIsNotNone(user)
            self.assertEqual(set(user["roles"].split(",")), {"admin", "ux", "api", "mcp"})
            security.bootstrap()
            self.assertEqual(store.count_users(), 1)

    def test_a_short_configured_password_still_works(self):
        folder = tempfile.mkdtemp(prefix="docflow-boot-")
        with mock.patch.dict(os.environ, {"DOCFLOW_DATA_DIR": folder, "DOCFLOW_AUTH": "on", "DOCFLOW_ADMIN_USER": "chris", "DOCFLOW_ADMIN_PASSWORD": "short"}):
            security.bootstrap()
            self.assertIsNotNone(store.authenticate("chris", "short"))

    def test_an_invalid_admin_name_is_reported_not_raised(self):
        folder = tempfile.mkdtemp(prefix="docflow-boot-")
        with mock.patch.dict(os.environ, {"DOCFLOW_DATA_DIR": folder, "DOCFLOW_AUTH": "on", "DOCFLOW_ADMIN_USER": "Chris Royles", "DOCFLOW_ADMIN_PASSWORD": PASSWORD}):
            with mock.patch("builtins.print") as printed:
                security.bootstrap()
            self.assertEqual(store.count_users(), 0)
            self.assertIn("could not create the first admin user", printed.call_args[0][0])
            with self.assertRaisesRegex(security.BadRequest, "application log"):
                routes.check_credentials("Chris Royles", PASSWORD, "127.0.0.1")

    def test_sign_in_recreates_the_admin_after_the_store_is_deleted(self):
        folder = tempfile.mkdtemp(prefix="docflow-boot-")
        with mock.patch.dict(os.environ, {"DOCFLOW_DATA_DIR": folder, "DOCFLOW_AUTH": "on", "DOCFLOW_ADMIN_PASSWORD": PASSWORD}):
            security.bootstrap()
            os.remove(os.path.join(folder, "security.db"))
            self.assertEqual(routes.check_credentials("admin", PASSWORD, "127.0.0.1")["username"], "admin")

    def test_passwords_are_hashed(self):
        stored = store.hash_password(PASSWORD)
        self.assertTrue(re.match(r"^scrypt\$", stored))
        self.assertNotIn(PASSWORD, stored)
        self.assertTrue(store.verify_password(PASSWORD, stored))


if __name__ == "__main__":
    unittest.main()
