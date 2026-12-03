"""Starter questions for a new chat, written from a knowledge base's saved summary.

They are made once for each summary and LLM, then kept with the knowledge base. Opening a new
chat reads them back, so the model is only called again after the documents change or the LLM
is switched.
"""

import hashlib
import json
import logging
import re
import threading

from backend import db, model_settings, models

log = logging.getLogger("docflow")

COUNT = 5
MAX_QUESTION_CHARS = 200
MAX_SUMMARY_CHARS = 8000

_lock = threading.Lock()
_BULLET = re.compile(r"^\s*(?:[-*\u2022]|\d+[.)])\s*")


def cache_key(summary: str, cfg: dict) -> str:
    llm = cfg["llm"]
    return hashlib.sha256(f"{llm['provider']}:{llm['model']}\n{summary}".encode("utf-8")).hexdigest()


def prompt(summary: str) -> str:
    return "\n".join(
        [
            f"Write {COUNT} short questions a reader might ask about the text below.",
            "Each must make sense on its own, be answerable from the text, and cover a different part of it.",
            'Reply with only a JSON array of strings, like ["...?", "...?"].',
            "",
            "Text:",
            summary[:MAX_SUMMARY_CHARS],
        ]
    )


def parse(reply: str) -> list[str]:
    """Questions from a model reply: a JSON array of strings, or one question per line."""
    candidates: list = []
    start, end = reply.find("["), reply.rfind("]")
    if 0 <= start < end:
        try:
            data = json.loads(reply[start : end + 1])
            candidates = data if isinstance(data, list) else []
        except ValueError:
            candidates = []
    if not candidates:
        candidates = [_BULLET.sub("", line) for line in reply.splitlines()]
    seen: set[str] = set()
    found: list[str] = []
    for candidate in candidates:
        text = str(candidate.get("question") if isinstance(candidate, dict) else candidate).strip().strip('"').strip()
        if not text.endswith("?") or text.lower() in seen:
            continue
        seen.add(text.lower())
        found.append(text[:MAX_QUESTION_CHARS])
        if len(found) == COUNT:
            break
    return found


def for_knowledge_base(row: dict) -> dict:
    """{"questions": [...], "reason": "..."} for a knowledge base row. Cached per summary and LLM."""
    summary = row.get("summary") or ""
    if not summary.strip():
        return {"questions": [], "reason": "The knowledge base has no text yet."}
    cfg = model_settings.load()
    if cfg["llm"]["provider"] == "none":
        return {"questions": [], "reason": "No LLM is configured."}
    key = cache_key(summary, cfg)
    if row.get("starters_key") == key:
        return {"questions": json.loads(row.get("starters") or "[]"), "reason": ""}
    with _lock:
        try:
            questions = parse(models.generate(cfg, prompt(summary), "llm"))
        except Exception as exc:
            message = model_settings.redact(str(exc), cfg)
            log.warning("Could not write starter questions for %s: %s", row["id"], message)
            return {"questions": [], "reason": message}
        if questions:
            db.set_starters(row["id"], json.dumps(questions), key)
    return {"questions": questions, "reason": "" if questions else "The LLM did not return any questions."}
