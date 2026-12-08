"""Knowledge base operations shared by the REST API and the MCP tools."""

import json
import logging
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from backend import audit, bedrock, chats, db, followups, google_drive, indexing, judge, model_settings, models, progress, security, vectors, web_import
from backend import starters, stopping
from backend import cite_marks, describe
from backend import summary as summaries
from backend.chunking import chunk_located
from backend.embeddings import embed
from backend.errors import BadRequest, Forbidden, NotFound
from backend.extract import extract
from backend.settings import max_chunks, max_upload_bytes, sample_path

log = logging.getLogger("docflow")

MAX_RERANK_POOL = 100
_DISTANCES = {"cosine", "euclid", "dot"}
_ALGORITHMS = {"hnsw", "exact"}


def list_knowledge_bases() -> list[dict]:
    """The caller's own knowledge bases and the public ones; every one for an admin."""
    return [_with_access(row, summary=False) for row in db.list_kbs()]


def get_knowledge_base(kb_id: str) -> dict:
    """A base with its summary: the start of each of its documents, combined into at most 500 words."""
    row = _require(kb_id)
    if row["document_count"] and not row["summary"] and security.owns(row["owner"]) and kb_id not in _summary_tried:
        # Documents loaded before summaries existed: build theirs from the index, once.
        _summary_tried.add(kb_id)
        try:
            row = _refresh_summary(kb_id)
        except Exception:
            log.exception("Could not build the summary of knowledge base %s", kb_id)
    return _with_access(row)


def create_knowledge_base(payload: dict) -> dict:
    """Create a base. It keeps the embedding model configured right now,
    because the model sets the size of every vector in its Qdrant collection."""
    name = _name(payload.get("name", ""))
    description = str(payload.get("description") or "").strip()
    if len(description) > 500:
        raise BadRequest("Description must be 500 characters or fewer.")
    chunk_size, chunk_overlap = check_chunking(payload.get("chunk_size", 800), payload.get("chunk_overlap", 120))
    visibility = security.check_visibility(payload.get("visibility"))
    distance = str(payload.get("distance") or "cosine")
    algorithm = str(payload.get("nn_algorithm") or "hnsw")
    _check_index(distance, algorithm)
    embedding = model_settings.load()["embedding"]
    dim = int(embedding["dimensions"])
    kb_id = str(uuid.uuid4())
    collection = "kb" + kb_id.replace("-", "")
    vectors.create_collection(collection, dim, distance)
    try:
        db.insert_kb(
            {
                "id": kb_id,
                "name": name,
                "description": description,
                "chunk_size": chunk_size,
                "chunk_overlap": chunk_overlap,
                "nn_algorithm": algorithm,
                "distance": distance,
                "embed_provider": embedding["provider"],
                "embed_model": embedding["model"],
                "embed_dim": dim,
                "collection": collection,
                "created_at": _now(),
                "owner": security.new_owner(),
                "visibility": visibility,
            }
        )
    except Exception:
        vectors.drop_collection(collection)
        raise
    return get_knowledge_base(kb_id)


def update_knowledge_base(kb_id: str, payload: dict) -> dict:
    current = _editable(kb_id)
    fields: dict = {}
    if "visibility" in payload:
        fields["visibility"] = security.check_visibility(payload.get("visibility"), current["visibility"])
    if "owner" in payload and payload.get("owner") != current["owner"]:
        fields["owner"] = security.check_new_owner(payload.get("owner"))
    if "name" in payload:
        fields["name"] = _name(payload.get("name", ""))
    if "description" in payload:
        description = str(payload.get("description") or "").strip()
        if len(description) > 500:
            raise BadRequest("Description must be 500 characters or fewer.")
        fields["description"] = description
    if "chunk_size" in payload or "chunk_overlap" in payload:
        size = payload.get("chunk_size", current["chunk_size"])
        overlap = payload.get("chunk_overlap", current["chunk_overlap"])
        fields["chunk_size"], fields["chunk_overlap"] = check_chunking(size, overlap)
    if "nn_algorithm" in payload:
        algorithm = str(payload.get("nn_algorithm") or "")
        _check_index(current["distance"], algorithm)
        fields["nn_algorithm"] = algorithm
    db.update_kb(kb_id, fields)
    return get_knowledge_base(kb_id)


def delete_knowledge_base(kb_id: str) -> None:
    current = _editable(kb_id)
    db.delete_kb(kb_id)
    try:
        vectors.drop_collection(current["collection"])
    except Exception:
        log.exception("Could not drop Qdrant collection %s", current["collection"])


def list_documents(kb_id: str) -> list[dict]:
    """The base's documents with a title, short summary and reference each.

    A document loaded before these were kept gets them now, from its stored start.
    """
    current = _require(kb_id)
    rows = db.list_documents(kb_id)
    for row in rows:
        if not row["title"]:
            text = row["excerpt"]
            if not text and security.owns(current["owner"]):
                try:
                    text = summaries.from_chunks(vectors.document_start(current["collection"], row["id"], summaries.BACKFILL_CHUNKS))
                except Exception:
                    log.exception("Could not read the start of document %s", row["id"])
            row.update(describe.describe(row["filename"], text, row["source_url"], "", "", row["created_at"]))
            if security.owns(current["owner"]):
                db.set_description(kb_id, row["id"], row)
        row.pop("excerpt", None)
    return rows


INDEX_BATCH = 64


def _batch_size(current: dict) -> int:
    if current["embed_provider"] == "bedrock":
        return bedrock.batch_size(current["embed_model"])
    return INDEX_BATCH


def add_document(kb_id: str, filename: str, data: bytes, progress_id: str = "", source_url: str = "") -> dict:
    """Read, chunk, embed, and store one file.

    Chunks are embedded and stored a batch at a time, so `progress_id` can report
    how many chunks exist, how many are embedded, and how many are in the vector store.
    """
    progress.start(progress_id, filename)
    try:
        return _index(kb_id, filename, data, progress_id, source_url)
    except Exception as exc:
        progress.update(progress_id, phase="failed", error=str(exc))
        raise


def _index(kb_id: str, filename: str, data: bytes, progress_id: str, source_url: str = "") -> dict:
    current = _editable(kb_id)
    safe_name = Path(filename or "document.txt").name
    if not safe_name or safe_name in {".", ".."}:
        raise BadRequest("The upload needs a file name.")
    size_limit = max_upload_bytes()
    if size_limit and len(data) > size_limit:
        raise BadRequest(f"Files must be {size_limit // (1024 * 1024)} MB or smaller (DOCFLOW_MAX_UPLOAD_MB).")
    document = extract(safe_name, data)
    if not document.text:
        raise BadRequest("No text could be read from that file.")
    progress.update(progress_id, phase="chunking")
    excerpt = summaries.first_words(document.text)
    created = _now()
    details = describe.describe(safe_name, document.text, source_url, document.title, document.author, created)
    located = chunk_located(document.text, current["chunk_size"], current["chunk_overlap"])
    pieces = [piece for piece, _, _ in located]
    limit = max_chunks()
    if limit and len(pieces) > limit:
        raise BadRequest(
            f"That file produced {len(pieces)} chunks. The limit is {limit}. "
            "Use a larger chunk size, or raise DOCFLOW_MAX_CHUNKS (0 removes the limit)."
        )
    progress.update(progress_id, phase="embedding", chunks=len(pieces))
    document_id = str(uuid.uuid4())
    size = _batch_size(current)
    batches = [(start, located[start : start + size]) for start in range(0, len(located), size)]
    totals = {"embedded": 0, "stored": 0}
    lock = threading.Lock()

    def index_batch(batch):
        start, items = batch
        with indexing.slot():
            embedded = embed(
                current["embed_provider"], current["embed_model"], current["embed_dim"], [piece for piece, _, _ in items], "document"
            )
        with lock:
            totals["embedded"] += len(items)
            progress.update(progress_id, embedded=totals["embedded"])
        vectors.upsert(
            current["collection"],
            [
                {
                    "id": str(uuid.uuid4()),
                    "vector": vector,
                    "payload": {
                        "document_id": document_id,
                        "filename": safe_name,
                        "chunk_index": start + offset,
                        "text": piece,
                        **({"source_url": source_url} if source_url else {}),
                        **document.locate(first, last),
                    },
                }
                for offset, ((piece, first, last), vector) in enumerate(zip(items, embedded))
            ],
        )
        with lock:
            totals["stored"] += len(items)
            progress.update(progress_id, stored=totals["stored"])

    try:
        indexing.run(batches, index_batch)
        row = {
            "id": document_id,
            "kb_id": kb_id,
            "filename": safe_name,
            "byte_size": len(data),
            "chunk_count": len(pieces),
            "created_at": created,
            "source_url": source_url,
            "excerpt": excerpt,
            **details,
        }
        db.insert_document(row)
    except Exception:
        # A file is all or nothing: drop the chunks already stored.
        try:
            vectors.delete_document(current["collection"], document_id)
        except Exception:
            log.exception("Could not remove partial chunks of %s", safe_name)
        raise
    _refresh_summary_quietly(kb_id)
    progress.update(progress_id, phase="done")
    return {key: value for key, value in row.items() if key != "excerpt"}


def add_drive_file(kb_id: str, file_id: str, progress_id: str = "") -> dict:
    """Download one Google Drive file and index it like an upload."""
    _editable(kb_id)
    _require_drive_access()
    progress.start(progress_id, "")
    try:
        filename, data = google_drive.fetch(file_id)
    except Exception as exc:
        progress.update(progress_id, phase="failed", error=str(exc))
        raise
    return add_document(kb_id, filename, data, progress_id)


def add_url(kb_id: str, url: str, progress_id: str = "") -> dict:
    """Download a web page or file and index it. Google Docs links use the Drive connection."""
    _editable(kb_id)
    progress.start(progress_id, str(url).strip())
    progress.update(progress_id, phase="downloading")
    try:
        address = web_import.normalise(url)
        file_id = google_drive.id_from_url(address)
        if file_id:
            _require_drive_access()
            filename, data = google_drive.fetch(file_id)
        else:
            fetched = web_import.fetch(address)
            filename, data = fetched.filename, fetched.data
    except Exception as exc:
        progress.update(progress_id, phase="failed", error=str(exc))
        raise
    return add_document(kb_id, filename, data, progress_id, source_url=address)


def add_text(kb_id: str, title: str, text: str, progress_id: str = "") -> dict:
    """Index text the user pasted in."""
    _editable(kb_id)
    text = str(text or "").strip()
    if not text:
        raise BadRequest("Paste some text first.")
    name = web_import.clean_name(str(title or "").strip() or f"Pasted text {datetime.now().strftime('%Y-%m-%d %H%M')}", ".txt")
    return add_document(kb_id, name, text.encode("utf-8"), progress_id)


def add_sample(kb_id: str) -> dict:
    _editable(kb_id)
    path = sample_path()
    if not path.is_file():
        raise BadRequest("The sample handbook is not in this project.")
    return add_document(kb_id, path.name, path.read_bytes())


def delete_document(kb_id: str, document_id: str) -> None:
    current = _editable(kb_id)
    vectors.delete_document(current["collection"], document_id)
    if not db.delete_document(kb_id, document_id):
        raise NotFound("Document not found.")
    _refresh_summary_quietly(kb_id)


def search(name_or_id: str, question: str, top_k: int = 5) -> dict:
    """Return the passages closest to the question, with no generated answer."""
    current = resolve(name_or_id)
    cfg = model_settings.load()
    hits, rerank_error = _retrieve(current, question, top_k, cfg)
    result = {"knowledge_base": _brief(current), "citations": hits}
    if rerank_error:
        result["rerank"] = _rerank_info(cfg, rerank_error)
    return result


def ask(name_or_id: str, question: str, top_k: int = 5, source: str = "api", conversation_id: str = "") -> dict:
    """Answer from retrieved passages.

    With an LLM configured, the model must use those passages. Without one, the
    answer is the passages themselves, so the result is still grounded.
    """
    started = time.monotonic()
    current = resolve(name_or_id)
    question = question.strip()
    if not question:
        raise BadRequest("Enter a question.")
    if conversation_id:
        chats.check(current["id"], conversation_id)
    cfg = model_settings.load()
    brief = _brief(current)
    if current["document_count"] == 0:
        return {"knowledge_base": brief, "answer": "This knowledge base has no documents yet.", "mode": "empty", "citations": [], "elapsed_ms": _elapsed(started)}
    hits, rerank_error = _retrieve(current, question, top_k, cfg)
    if not hits:
        return {"knowledge_base": brief, "answer": "No matching passages were found.", "mode": "empty", "citations": [], "elapsed_ms": _elapsed(started)}
    stopping.check()
    llm, rerank = cfg["llm"], cfg["rerank"]
    if llm["provider"] != "none":
        answer = cite_marks.normalise(models.generate(cfg, _prompt(question, hits)))
        mode = "llm"
    else:
        answer = _passages(hits)
        mode = "retrieval"
    stopping.check()
    result = {
        "knowledge_base": brief,
        "answer": answer,
        "mode": mode,
        "llm": {"provider": llm["provider"], "model": llm["model"]} if mode == "llm" else None,
        "rerank": _rerank_info(cfg, rerank_error) if rerank["provider"] != "none" else None,
        "elapsed_ms": _elapsed(started),
        "citations": hits,
    }
    if source == "ui" and not conversation_id:
        conversation_id = chats.start(current["id"], question)
    result["conversation_id"] = conversation_id or None
    result["interaction_id"] = _audit(result, current, question, cfg, _top_k(top_k), source, conversation_id)
    if conversation_id:
        chats.touch(conversation_id)
    return result


def _elapsed(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


def _audit(
    result: dict, current: dict, question: str, cfg: dict, top_k: int, source: str, conversation_id: str = ""
) -> str | None:
    """Log the answer for review. A logging failure must never cost the user their answer."""
    try:
        interaction_id = audit.record(
            {
                "source": source if source in ("ui", "mcp", "api") else "api",
                "kb_id": current["id"],
                "kb_name": current["name"],
                "question": question,
                "answer": result["answer"],
                "mode": result["mode"],
                "top_k": top_k,
                "llm_provider": cfg["llm"]["provider"] if result["mode"] == "llm" else "",
                "llm_model": cfg["llm"]["model"] if result["mode"] == "llm" else "",
                "rerank_provider": cfg["rerank"]["provider"],
                "rerank_model": cfg["rerank"]["model"],
                "embed_provider": cfg["embedding"]["provider"],
                "embed_model": cfg["embedding"]["model"],
                "chunk_size": current["chunk_size"],
                "chunk_overlap": current["chunk_overlap"],
                "nn_algorithm": current["nn_algorithm"],
                "elapsed_ms": result["elapsed_ms"],
                "conversation_id": conversation_id or None,
                "citations": result["citations"],
            }
        )
    except Exception:
        log.exception("Could not write the audit record")
        return None
    result["scoring"] = result["mode"] == "llm" and judge.enabled(cfg)
    result["suggesting"] = result["mode"] == "llm" and followups.enabled()
    if result["scoring"] or result["suggesting"]:
        judge.schedule(interaction_id)
    return interaction_id


def resolve(name_or_id: str) -> dict:
    """Find a knowledge base by id, or by exact name when that name is unique."""
    row = db.get_kb(name_or_id)
    if row:
        return row
    matches = db.find_by_name(name_or_id)
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise NotFound(f"No knowledge base named {name_or_id!r}.")
    ids = ", ".join(item["id"] for item in matches)
    raise BadRequest(f"More than one knowledge base is named {name_or_id!r}. Use an id: {ids}")


def _retrieve(current: dict, question: str, top_k: int, cfg: dict) -> tuple[list[dict], str]:
    """Vector search, then re-rank when a re-rank model is configured.

    The re-ranker needs more candidates than the final count to be useful, so
    it reorders a larger pool and the best `top_k` are kept. Returns the passages
    and the re-rank error, if the re-rank model failed and vector order was kept.
    """
    question = question.strip()
    if not question:
        raise BadRequest("Enter a question.")
    limit = _top_k(top_k)
    if current["document_count"] == 0:
        return [], ""
    query = embed(
        current["embed_provider"], current["embed_model"], current["embed_dim"], [question], "query", cfg
    )[0]
    reranking = cfg["rerank"]["provider"] != "none"
    pool = min(max(limit * 4, 20), MAX_RERANK_POOL) if reranking else limit
    hits = vectors.search(current["collection"], query, pool, current["nn_algorithm"])
    return models.rerank_hits(cfg, question, hits, limit)


def _rerank_info(cfg: dict, error: str) -> dict:
    info = {"provider": cfg["rerank"]["provider"], "model": cfg["rerank"]["model"]}
    if error:
        info.update(error=error, fallback="vector_order")
    return info


def _prompt(question: str, citations: list[dict]) -> str:
    lines = [
        "Answer the question using only the passages below.",
        "Cite a passage as [1] or [2] when you use it, in plain square brackets with only the number.",
        "If the passages do not contain the answer, say so.",
        "",
    ]
    for index, item in enumerate(citations, start=1):
        place = f"{item['location']}, " if item.get("location") else ""
        lines.append(f"[{index}] {item['filename']} ({place}chunk {item['chunk_index']})")
        lines.append(item["text"])
        lines.append("")
    lines.append(f"Question: {question}")
    return "\n".join(lines)


def _passages(citations: list[dict]) -> str:
    lines = ["Retrieved passages:"]
    for index, item in enumerate(citations, start=1):
        lines.append(f"[{index}] {item['filename']}: {item['text']}")
    return "\n\n".join(lines)


def _require(kb_id: str) -> dict:
    """A knowledge base the caller may see. Others are reported as missing, so their names stay private."""
    row = db.get_kb(kb_id)
    if row is None:
        raise NotFound("Knowledge base not found.")
    return row


def _editable(kb_id: str) -> dict:
    """A knowledge base the caller may change: their own, or any for an admin."""
    row = _require(kb_id)
    if not security.owns(row["owner"]):
        raise Forbidden("Only the owner or an admin can change this knowledge base.")
    return row


def starter_questions(kb_id: str) -> dict:
    """Questions to start a new chat with, written from the base's summary."""
    return starters.for_knowledge_base(_require(kb_id))


def _with_access(row: dict, summary: bool = True) -> dict:
    """A knowledge base for the API. The summary is long, so lists leave it out."""
    data = {**row, "can_edit": security.owns(row["owner"])}
    data.pop("starters_key", None)
    data.pop("starters", None)
    sources = json.loads(data.pop("summary_docs", None) or "[]")
    if summary:
        data["summary_documents"] = sources
    else:
        data.pop("summary", None)
    return data


_summary_lock = threading.Lock()
_summary_tried: set[str] = set()


def _refresh_summary(kb_id: str) -> dict:
    """Rebuild the base's summary from its documents' excerpts and keep it with the base.

    A document loaded before excerpts were stored gets one from the first chunks in the index.
    """
    with _summary_lock:
        current = db.get_kb(kb_id)
        if current is None:
            raise NotFound("Knowledge base not found.")
        rows = db.document_excerpts(kb_id)
        for row in rows:
            if row["excerpt"]:
                continue
            chunks = vectors.document_start(current["collection"], row["id"], summaries.BACKFILL_CHUNKS)
            row["excerpt"] = summaries.from_chunks(chunks)
            if row["excerpt"]:
                db.set_excerpt(kb_id, row["id"], row["excerpt"])
        text, names = summaries.combine([(row["filename"], row["excerpt"]) for row in rows])
        db.update_kb(kb_id, {"summary": text, "summary_docs": json.dumps(names)})
        return db.get_kb(kb_id)


def _refresh_summary_quietly(kb_id: str) -> None:
    """The document is already stored, so a summary problem must not fail the upload or delete."""
    try:
        _refresh_summary(kb_id)
    except Exception:
        log.exception("Could not update the summary of knowledge base %s", kb_id)


def _require_drive_access() -> None:
    """The Google Drive connection is the app's, so only admins may import through it."""
    if not security.is_admin():
        raise Forbidden("Only an admin can import from Google Drive, because it uses the app's Google connection.")


def _brief(row: dict) -> dict:
    return {"id": row["id"], "name": row["name"]}


def _name(value: str) -> str:
    name = str(value).strip()
    if not name:
        raise BadRequest("A knowledge base needs a name.")
    if len(name) > 80:
        raise BadRequest("Name must be 80 characters or fewer.")
    return name


def check_chunking(size: object, overlap: object) -> tuple[int, int]:
    size_n = _int(size, "chunk_size")
    overlap_n = _int(overlap, "chunk_overlap")
    if size_n < 100 or size_n > 8000:
        raise BadRequest("chunk_size must be between 100 and 8000 characters.")
    if overlap_n < 0 or overlap_n >= size_n:
        raise BadRequest("chunk_overlap must be zero or more and smaller than chunk_size.")
    return size_n, overlap_n


def _check_index(distance: str, algorithm: str) -> None:
    if distance not in _DISTANCES:
        raise BadRequest("distance must be cosine, euclid, or dot.")
    if algorithm not in _ALGORITHMS:
        raise BadRequest("nn_algorithm must be hnsw or exact.")


def _top_k(value: object) -> int:
    number = _int(value, "top_k")
    if number < 1 or number > 20:
        raise BadRequest("top_k must be between 1 and 20.")
    return number


def _int(value: object, label: str) -> int:
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise BadRequest(f"{label} must be a whole number.") from exc


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()
