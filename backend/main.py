"""FastAPI application: JSON API, React UI, and the MCP endpoint."""

import csv
import io
import json
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, File, Header, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.openapi.utils import get_openapi
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response

from backend import accesslog, advanced, audit, chats, chunk_preview, flow_service, google_drive, judge, model_settings, model_test, progress, security, service, stopping
from backend.catalog import public_catalog
from backend.errors import BadRequest, Forbidden, NotFound
from backend.mcp_server import mcp, transport_security
from backend.security import oauth, routes as auth_routes
from backend.security.middleware import PUBLIC_API, SecurityMiddleware
from backend.settings import ROOT, audit_retention_days

DIST = ROOT / "frontend" / "dist"

accesslog.install()
advanced.apply()

# The MCP route is registered on this app, not mounted under a sub-path.
# A Starlette Mount only matches /mcp/ (with a slash). MCP clients post to /mcp.
mcp_app = mcp.streamable_http_app(
    streamable_http_path="/mcp",
    json_response=True,
    stateless_http=True,
    transport_security=transport_security(),
    host="127.0.0.1",
)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # A mounted Starlette app does not run its own lifespan. The session
    # manager has to be started here or every MCP request fails.
    _call_quietly(security.bootstrap)
    _call_quietly(flow_service.announce)
    _call_quietly(lambda: audit.purge(audit_retention_days()))
    async with mcp.session_manager.run():
        yield


API_DESCRIPTION = """REST API for DocFlow: knowledge bases, documents, chat, settings and quality.

**Signed in to DocFlow in this browser?** Then everything on this page works with your own session, including writes: no
token is needed.

**External clients (scripts, other services) use an API token.** Press **Authorize** and paste the token (just the token,
without the word Bearer); a token overrides your session. Make one on the app's **Access** page (choose the `api`
audience), or `POST /api/auth/tokens`. Tokens made for `mcp` only do not work here. From curl:

    curl -H "Authorization: Bearer $TOKEN" $APP_URL/api/knowledge-bases"""

app = FastAPI(
    title="DocFlow",
    description=API_DESCRIPTION,
    lifespan=lifespan,
    redirect_slashes=False,
    docs_url=None,
    swagger_ui_parameters={"persistAuthorization": True},
)

# Swagger sends the browser's session cookie by itself. For writes the app also wants the session's CSRF token, so the page
# reads it once from /api/auth/session and adds it to every request that changes data.
_CSRF_FOR_DOCS = """
    window.__csrf = "";
    fetch("api/auth/session", {credentials: "same-origin"}).then((r) => r.json()).then((s) => { window.__csrf = s.csrf || ""; }).catch(() => {});
    const ui = SwaggerUIBundle({
        requestInterceptor: (req) => {
            if (window.__csrf && !/^(GET|HEAD|OPTIONS)$/i.test(req.method) && !req.headers["X-CSRF-Token"]) {
                req.headers["X-CSRF-Token"] = window.__csrf;
            }
            return req;
        },"""


@app.get("/docs", include_in_schema=False)
def docs() -> HTMLResponse:
    page = get_swagger_ui_html(
        openapi_url="openapi.json", title="DocFlow API", swagger_ui_parameters=app.swagger_ui_parameters
    ).body.decode()
    return HTMLResponse(page.replace("    const ui = SwaggerUIBundle({", _CSRF_FOR_DOCS, 1))


def _openapi() -> dict:
    """The API's OpenAPI document, with the bearer-token scheme that makes Swagger's Authorize button appear."""
    if app.openapi_schema:
        return app.openapi_schema
    schema = get_openapi(title=app.title, version="1.0.0", description=app.description, routes=app.routes)
    schema.setdefault("components", {})["securitySchemes"] = {
        "BearerToken": {
            "type": "http",
            "scheme": "bearer",
            "description": "An API token (audience `api`) from the Access page or `POST /api/auth/tokens`. Paste the token only.",
        }
    }
    for path, item in schema.get("paths", {}).items():
        if not path.startswith("/api/") or path in PUBLIC_API:
            continue
        for method, operation in item.items():
            if method in ("get", "post", "put", "patch", "delete"):
                operation["security"] = [{"BearerToken": []}]
                operation.setdefault("responses", {}).setdefault("401", {"description": "Missing, expired or revoked token."})
    app.openapi_schema = schema
    return schema


app.openapi = _openapi
for route in mcp_app.routes:
    app.router.routes.insert(0, route)
app.add_middleware(SecurityMiddleware)
app.include_router(auth_routes.router)
app.include_router(oauth.router)


def _call_quietly(func) -> None:
    try:
        func()
    except Exception:
        logging.getLogger("docflow").exception("Startup task failed")


def _call(func):
    try:
        return func()
    except BadRequest as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except NotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Forbidden as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok", "qdrant": "remote" if _remote_qdrant() else "embedded", "mcp_path": "/mcp"}


@app.get("/.well-known/flow-service.json", include_in_schema=False)
def flow_service_manifest() -> dict:
    """What this app offers and needs, for hubs such as WeaveFlow. Public; no secrets."""
    return flow_service.manifest()


@app.get("/api/peers")
def get_peers() -> dict:
    """The other Flow services in this workspace, as shared by a registry such as WeaveFlow. Names, URLs and capabilities; no secrets."""
    return flow_service.peers()


@app.put("/api/peers")
def put_peers(payload: dict) -> dict:
    """Replace the list of peers: `{"registry": {"name", "url"}, "peers": [...]}`. Admin only; WeaveFlow keeps it up to date."""
    return _call(lambda: flow_service.set_peers(payload))


@app.get("/api/catalog")
def catalog() -> dict:
    return public_catalog()


@app.post("/api/chunk-preview/sample")
def chunk_sample(payload: dict) -> dict:
    return _call(lambda: chunk_preview.sample(bool(payload.get("use_llm"))))


@app.post("/api/chunk-preview")
def chunk_boundaries(payload: dict) -> dict:
    return _call(
        lambda: chunk_preview.preview(payload.get("text"), payload.get("chunk_size"), payload.get("chunk_overlap"))
    )


@app.get("/api/advanced")
def advanced_settings() -> dict:
    return advanced.public()


@app.put("/api/advanced")
def advanced_save(payload: dict) -> dict:
    return _call(lambda: advanced.update(payload))


@app.get("/api/models")
def get_models() -> dict:
    return model_settings.public(model_settings.load())


@app.put("/api/models")
def put_models(payload: dict) -> dict:
    return _call(lambda: model_settings.save_update(payload))


@app.post("/api/models/test")
def test_model(payload: dict) -> dict:
    return _call(lambda: model_test.run(str(payload.get("role") or ""), payload.get("settings") or {}))


@app.get("/api/agent")
def agent() -> dict:
    return {
        "mcp_path": "/mcp",
        "transport": "streamable-http",
        "tools": [
            {
                "name": "list_knowledge_bases",
                "description": "List knowledge bases and their settings.",
            },
            {
                "name": "search_knowledge_base",
                "description": "Return the passages closest to a question.",
            },
            {
                "name": "ask_knowledge_base",
                "description": "Return a grounded answer and the passages it came from.",
            },
        ],
    }


@app.get("/api/knowledge-bases")
def list_knowledge_bases() -> dict:
    return {"knowledge_bases": service.list_knowledge_bases()}


@app.post("/api/knowledge-bases", status_code=201)
def create_knowledge_base(payload: dict) -> dict:
    return _call(lambda: service.create_knowledge_base(payload))


@app.get("/api/knowledge-bases/{kb_id}")
def get_knowledge_base(kb_id: str) -> dict:
    return _call(lambda: service.get_knowledge_base(kb_id))


@app.get("/api/knowledge-bases/{kb_id}/starters")
def starter_questions(kb_id: str) -> dict:
    return _call(lambda: service.starter_questions(kb_id))


@app.patch("/api/knowledge-bases/{kb_id}")
def update_knowledge_base(kb_id: str, payload: dict) -> dict:
    return _call(lambda: service.update_knowledge_base(kb_id, payload))


@app.delete("/api/knowledge-bases/{kb_id}", status_code=204)
def delete_knowledge_base(kb_id: str) -> None:
    _call(lambda: service.delete_knowledge_base(kb_id))


@app.get("/api/knowledge-bases/{kb_id}/documents")
def list_documents(kb_id: str) -> dict:
    return {"documents": _call(lambda: service.list_documents(kb_id))}


@app.post("/api/knowledge-bases/{kb_id}/documents", status_code=201)
async def upload_document(
    kb_id: str, file: UploadFile = File(...), x_upload_id: str = Header(default="", max_length=100)
) -> dict:
    data = await file.read()
    # Indexing embeds every chunk and can take a while. A worker thread keeps the
    # server responsive and lets several uploads index at the same time.
    return await run_in_threadpool(
        lambda: _call(lambda: service.add_document(kb_id, file.filename or "document.txt", data, x_upload_id))
    )


@app.post("/api/knowledge-bases/{kb_id}/documents/google-drive", status_code=201)
async def import_drive_file(kb_id: str, payload: dict) -> dict:
    return await run_in_threadpool(
        lambda: _call(lambda: service.add_drive_file(kb_id, str(payload.get("file_id") or ""), str(payload.get("upload_id") or "")[:100]))
    )


@app.post("/api/knowledge-bases/{kb_id}/documents/url", status_code=201)
async def import_url(kb_id: str, payload: dict) -> dict:
    return await run_in_threadpool(
        lambda: _call(lambda: service.add_url(kb_id, str(payload.get("url") or ""), str(payload.get("upload_id") or "")[:100]))
    )


@app.post("/api/knowledge-bases/{kb_id}/documents/text", status_code=201)
async def import_text(kb_id: str, payload: dict) -> dict:
    return await run_in_threadpool(
        lambda: _call(
            lambda: service.add_text(
                kb_id, str(payload.get("title") or ""), str(payload.get("text") or ""), str(payload.get("upload_id") or "")[:100]
            )
        )
    )


@app.get("/api/uploads/{upload_id}")
def upload_progress(upload_id: str) -> dict:
    job = progress.get(upload_id)
    if job is None:
        raise HTTPException(status_code=404, detail="No indexing is in progress under that id.")
    return job


@app.get("/api/google")
def google_status() -> dict:
    return google_drive.public()


@app.put("/api/google")
def google_save(payload: dict) -> dict:
    return _call(lambda: google_drive.save_credentials(payload))


@app.post("/api/google/connect")
def google_connect(payload: dict) -> dict:
    return _call(lambda: {"url": google_drive.begin(str(payload.get("redirect_uri") or ""))})


@app.get("/api/google/callback")
def google_callback(code: str = "", state: str = "", error: str = "") -> RedirectResponse:
    """Google sends the browser back here. The result is shown on the Google Drive page."""
    if error:
        message = "Google sign-in was cancelled." if error == "access_denied" else f"Google sign-in failed: {error}"
    elif not code:
        message = "Google did not send a sign-in code."
    else:
        try:
            google_drive.finish(code, state)
            return RedirectResponse("/#/google?connected=1", status_code=303)
        except BadRequest as exc:
            message = str(exc)
    return RedirectResponse(f"/#/google?error={quote(message)}", status_code=303)


@app.post("/api/google/disconnect")
def google_disconnect() -> dict:
    return _call(google_drive.disconnect)


@app.get("/api/google/files")
async def google_files(parent: str = "", q: str = "", page_token: str = "") -> dict:
    return await run_in_threadpool(lambda: _call(lambda: google_drive.list_files(parent, q, page_token)))


@app.post("/api/knowledge-bases/{kb_id}/sample", status_code=201)
def load_sample(kb_id: str) -> dict:
    return _call(lambda: service.add_sample(kb_id))


@app.delete("/api/knowledge-bases/{kb_id}/documents/{document_id}", status_code=204)
def delete_document(kb_id: str, document_id: str) -> None:
    _call(lambda: service.delete_document(kb_id, document_id))


@app.post("/api/knowledge-bases/{kb_id}/search")
def search(kb_id: str, payload: dict) -> dict:
    return _call(lambda: service.search(kb_id, str(payload.get("question") or ""), payload.get("top_k", 5)))


@app.post("/api/knowledge-bases/{kb_id}/ask")
def ask(kb_id: str, payload: dict) -> dict:
    source = "ui" if payload.get("source") == "ui" else "api"
    conversation_id = str(payload.get("conversation_id") or "")
    def answer():
        with stopping.watch(str(payload.get("request_id") or "")):
            return service.ask(kb_id, str(payload.get("question") or ""), payload.get("top_k", 5), source, conversation_id)

    return _call(answer)


@app.post("/api/questions/{request_id}/stop")
def stop_question(request_id: str) -> dict:
    """Stop a question asked with this `request_id`. Nothing of it is saved to the chat."""
    return stopping.stop(request_id)


@app.get("/api/knowledge-bases/{kb_id}/conversations")
def list_conversations(kb_id: str) -> dict:
    return _call(lambda: {"conversations": chats.list_for_kb(service.get_knowledge_base(kb_id)["id"])})


@app.get("/api/conversations/{conversation_id}")
def get_conversation(conversation_id: str) -> dict:
    return _call(lambda: chats.get(conversation_id))


@app.delete("/api/conversations/{conversation_id}", status_code=204)
def delete_conversation(conversation_id: str) -> None:
    _call(lambda: chats.delete(conversation_id))


@app.get("/api/interactions/{interaction_id}")
def interaction(interaction_id: str) -> dict:
    return _call(lambda: audit.get(interaction_id))


@app.post("/api/interactions/{interaction_id}/feedback")
def feedback(interaction_id: str, payload: dict) -> dict:
    return _call(
        lambda: audit.rate(
            interaction_id,
            str(payload.get("rating") or ""),
            str(payload.get("reason") or ""),
            str(payload.get("comment") or ""),
        )
    )


@app.post("/api/interactions/{interaction_id}/score")
def score(interaction_id: str) -> dict:
    return _call(lambda: judge.score_interaction(interaction_id))


@app.get("/api/audit")
def audit_list(kb_id: str = "", rating: str = "", scored: str = "", limit: int = 50, offset: int = 0) -> dict:
    return _call(lambda: audit.list_items(kb_id, rating, scored, limit, offset))


@app.get("/api/audit/export")
def audit_export(kb_id: str = "", format: str = "jsonl") -> Response:
    if format not in ("jsonl", "csv"):
        raise HTTPException(status_code=400, detail="format must be jsonl or csv.")
    items = list(audit.export(kb_id))
    if format == "jsonl":
        body = "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in items)
        media = "application/x-ndjson"
    else:
        body, media = _audit_csv(items), "text/csv"
    return Response(body, media_type=media, headers={"Content-Disposition": f'attachment; filename="docflow-audit.{format}"'})


_CSV_COLUMNS = (
    "id", "created_at", "username", "source", "kb_id", "kb_name", "question", "answer", "mode", "rating", "rating_reason",
    "rating_comment", "faithfulness", "relevance", "relevance_reason", "judge_model", "judge_error", "llm_provider",
    "llm_model", "rerank_provider", "rerank_model", "embed_provider", "embed_model", "chunk_size", "chunk_overlap",
    "nn_algorithm", "top_k", "elapsed_ms",
)


def _audit_csv(items: list[dict]) -> str:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(_CSV_COLUMNS)
    for item in items:
        # A leading = + - @ makes spreadsheets run the cell as a formula.
        writer.writerow(
            [f"'{value}" if isinstance(value, str) and value[:1] in ("=", "+", "-", "@") else value
             for value in (item.get(column) for column in _CSV_COLUMNS)]
        )
    return out.getvalue()


@app.get("/")
def index():
    page = DIST / "index.html"
    if page.is_file():
        return FileResponse(page)
    return {
        "message": "DocFlow API is running. Build frontend/ to serve the UI.",
        "mcp_path": "/mcp",
    }


@app.get("/{asset_path:path}")
def frontend(asset_path: str):
    if asset_path.startswith("api") or asset_path == "mcp" or asset_path.startswith("mcp/"):
        raise HTTPException(status_code=404, detail="Not found.")
    candidate = _safe_file(asset_path)
    if candidate is not None:
        return FileResponse(candidate)
    if "." in Path(asset_path).name:
        raise HTTPException(status_code=404, detail="Not found.")
    page = DIST / "index.html"
    if page.is_file():
        return FileResponse(page)
    raise HTTPException(status_code=404, detail="Not found.")


def _safe_file(asset_path: str) -> Path | None:
    if not asset_path or ".." in asset_path.split("/"):
        return None
    candidate = (DIST / asset_path).resolve()
    if not str(candidate).startswith(str(DIST.resolve())):
        return None
    if candidate.is_file():
        return candidate
    return None


def _remote_qdrant() -> bool:
    return bool(advanced.get("qdrant_url"))
