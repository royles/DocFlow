"""SQLite catalog of knowledge bases and the files uploaded into them, plus the audit tables.

Vectors live in Qdrant. This database only remembers the settings and the
file names, so the UI can list them without scanning the index.
"""

import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from backend import security
from backend.errors import Forbidden
from backend.settings import data_dir

_KB_COLUMNS = (
    "summary",
    "summary_docs",
    "name",
    "description",
    "chunk_size",
    "chunk_overlap",
    "nn_algorithm",
    "owner",
    "visibility",
)

# Chat and region moved to the global model settings.
_LEGACY_COLUMNS = ("chat_provider", "chat_model", "bedrock_region")


_init_lock = threading.Lock()
_ready: set[str] = set()


def _database() -> Path:
    """`docflow.db`, renamed from `ragflow.db` on first use after the rename."""
    folder = data_dir()
    database = folder / "docflow.db"
    legacy = folder / "ragflow.db"
    if not database.exists() and legacy.exists():
        with _init_lock:
            if not database.exists() and legacy.exists():
                for suffix in ("", "-wal", "-shm", "-journal"):
                    old = folder / f"ragflow.db{suffix}"
                    if old.exists():
                        old.rename(folder / f"docflow.db{suffix}")
    return database


@contextmanager
def connection() -> Iterator[sqlite3.Connection]:
    database = _database()
    key = str(database)
    # The schema is brought up to date once per database file. Doing it on every
    # connection let two requests race to add the same column after an upgrade.
    needs_init = key not in _ready or not database.exists()
    conn = sqlite3.connect(database, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    if needs_init:
        with _init_lock:
            if key not in _ready or conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'documents'").fetchone() is None:
                _init(conn)
                conn.commit()
                _ready.add(key)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _init(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS knowledge_bases (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            description TEXT NOT NULL,
            chunk_size INTEGER NOT NULL,
            chunk_overlap INTEGER NOT NULL,
            nn_algorithm TEXT NOT NULL,
            distance TEXT NOT NULL,
            embed_provider TEXT NOT NULL,
            embed_model TEXT NOT NULL,
            embed_dim INTEGER NOT NULL,
            collection TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS documents (
            id TEXT PRIMARY KEY,
            kb_id TEXT NOT NULL,
            filename TEXT NOT NULL,
            byte_size INTEGER NOT NULL,
            chunk_count INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY (kb_id) REFERENCES knowledge_bases(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS interactions (
            id TEXT PRIMARY KEY,
            created_at TEXT NOT NULL,
            source TEXT NOT NULL,
            kb_id TEXT NOT NULL,
            kb_name TEXT NOT NULL,
            question TEXT NOT NULL,
            answer TEXT NOT NULL,
            mode TEXT NOT NULL,
            top_k INTEGER NOT NULL,
            llm_provider TEXT NOT NULL DEFAULT '',
            llm_model TEXT NOT NULL DEFAULT '',
            rerank_provider TEXT NOT NULL DEFAULT '',
            rerank_model TEXT NOT NULL DEFAULT '',
            embed_provider TEXT NOT NULL DEFAULT '',
            embed_model TEXT NOT NULL DEFAULT '',
            chunk_size INTEGER,
            chunk_overlap INTEGER,
            nn_algorithm TEXT NOT NULL DEFAULT '',
            elapsed_ms INTEGER NOT NULL DEFAULT 0,
            citations TEXT NOT NULL DEFAULT '[]',
            judge_model TEXT NOT NULL DEFAULT '',
            judged_at TEXT,
            faithfulness REAL,
            faithfulness_claims TEXT NOT NULL DEFAULT '[]',
            relevance REAL,
            relevance_reason TEXT NOT NULL DEFAULT '',
            judge_error TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS interactions_created ON interactions(created_at);
        CREATE INDEX IF NOT EXISTS interactions_kb ON interactions(kb_id);
        CREATE TABLE IF NOT EXISTS feedback (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            interaction_id TEXT NOT NULL,
            rating TEXT NOT NULL,
            reason TEXT NOT NULL DEFAULT '',
            comment TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            FOREIGN KEY (interaction_id) REFERENCES interactions(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS feedback_interaction ON feedback(interaction_id);
        CREATE TABLE IF NOT EXISTS conversations (
            id TEXT PRIMARY KEY,
            kb_id TEXT NOT NULL,
            title TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (kb_id) REFERENCES knowledge_bases(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS conversations_kb ON conversations(kb_id, updated_at);
        """
    )
    _add_column(conn, "interactions", "conversation_id TEXT")
    _add_column(conn, "interactions", "followups TEXT")
    _add_column(conn, "documents", "source_url TEXT NOT NULL DEFAULT ''")
    # The first 500 words of each document, and the summary (at most 500 words) of them kept with the knowledge base.
    _add_column(conn, "documents", "excerpt TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "documents", "title TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "documents", "brief TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "documents", "reference TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "knowledge_bases", "summary TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "knowledge_bases", "summary_docs TEXT NOT NULL DEFAULT '[]'")
    # Starter questions for a new chat, and the summary and model they were written for.
    _add_column(conn, "knowledge_bases", "starters TEXT NOT NULL DEFAULT '[]'")
    _add_column(conn, "knowledge_bases", "starters_key TEXT NOT NULL DEFAULT ''")
    # Who asked: the signed-in user, or '' from before sign-in or with it turned off.
    _add_column(conn, "interactions", "username TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "conversations", "username TEXT NOT NULL DEFAULT ''")
    # Knowledge bases from before ownership belong to the first admin and stay shared.
    _add_column(conn, "knowledge_bases", "owner TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "knowledge_bases", "visibility TEXT NOT NULL DEFAULT 'private'")
    conn.execute(
        "UPDATE knowledge_bases SET owner = ?, visibility = 'public' WHERE owner = ''", (security.admin_name(),)
    )
    conn.execute("CREATE INDEX IF NOT EXISTS knowledge_bases_owner ON knowledge_bases(owner)")
    conn.execute("CREATE INDEX IF NOT EXISTS interactions_conversation ON interactions(conversation_id)")
    existing = {row["name"] for row in conn.execute("PRAGMA table_info(knowledge_bases)")}
    for column in _LEGACY_COLUMNS:
        if column in existing:
            try:
                conn.execute(f"ALTER TABLE knowledge_bases DROP COLUMN {column}")
            except sqlite3.OperationalError as exc:
                if "no such column" not in str(exc):
                    raise


def _add_column(conn: sqlite3.Connection, table: str, definition: str) -> None:
    """Add a column unless it is already there. Safe if another process or thread added it first."""
    try:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {definition}")
    except sqlite3.OperationalError as exc:
        if "duplicate column name" not in str(exc):
            raise


def insert_kb(row: dict[str, Any]) -> None:
    columns = ", ".join(row)
    placeholders = ", ".join("?" for _ in row)
    with connection() as conn:
        conn.execute(
            f"INSERT INTO knowledge_bases ({columns}) VALUES ({placeholders})",
            tuple(row.values()),
        )


def list_kbs() -> list[dict[str, Any]]:
    """The knowledge bases the caller may see."""
    visible, params = security.visible_sql("kb")
    with connection() as conn:
        rows = conn.execute(
            f"""
            SELECT kb.*,
                   (SELECT COUNT(*) FROM documents d WHERE d.kb_id = kb.id) AS document_count
            FROM knowledge_bases kb
            WHERE {visible}
            ORDER BY created_at DESC
            """,
            params,
        ).fetchall()
    return [_with_count(row) for row in rows]


def get_kb(kb_id: str) -> dict[str, Any] | None:
    """A knowledge base, or None when it does not exist or the caller may not see it."""
    visible, params = security.visible_sql("kb")
    with connection() as conn:
        row = conn.execute(
            f"""
            SELECT kb.*,
                   (SELECT COUNT(*) FROM documents d WHERE d.kb_id = kb.id) AS document_count
            FROM knowledge_bases kb
            WHERE kb.id = ? AND {visible}
            """,
            (kb_id, *params),
        ).fetchone()
    return _with_count(row) if row else None


def find_by_name(name: str) -> list[dict[str, Any]]:
    visible, params = security.visible_sql("kb")
    with connection() as conn:
        rows = conn.execute(
            f"""
            SELECT kb.*,
                   (SELECT COUNT(*) FROM documents d WHERE d.kb_id = kb.id) AS document_count
            FROM knowledge_bases kb
            WHERE kb.name = ? AND {visible}
            ORDER BY created_at
            """,
            (name, *params),
        ).fetchall()
    return [_with_count(row) for row in rows]


def update_kb(kb_id: str, fields: dict[str, Any]) -> None:
    allowed = {key: value for key, value in fields.items() if key in _KB_COLUMNS}
    if not allowed:
        return
    assignments = ", ".join(f"{key} = ?" for key in allowed)
    owned, params = security.owned_sql()
    with connection() as conn:
        cursor = conn.execute(
            f"UPDATE knowledge_bases SET {assignments} WHERE id = ? AND {owned}",
            (*allowed.values(), kb_id, *params),
        )
    if cursor.rowcount == 0:
        raise Forbidden("Only the owner or an admin can change this knowledge base.")


def delete_kb(kb_id: str) -> None:
    owned, params = security.owned_sql()
    with connection() as conn:
        cursor = conn.execute(f"DELETE FROM knowledge_bases WHERE id = ? AND {owned}", (kb_id, *params))
    if cursor.rowcount == 0:
        raise Forbidden("Only the owner or an admin can delete this knowledge base.")


def _owned_kb(kb_id: str) -> tuple[str, tuple]:
    """A condition that holds when the caller may change knowledge base `kb_id`."""
    owned, params = security.owned_sql()
    return f"EXISTS (SELECT 1 FROM knowledge_bases WHERE id = ? AND {owned})", (kb_id, *params)


def insert_document(row: dict[str, Any]) -> None:
    columns = ", ".join(row)
    placeholders = ", ".join("?" for _ in row)
    owned, params = _owned_kb(row["kb_id"])
    with connection() as conn:
        cursor = conn.execute(
            f"INSERT INTO documents ({columns}) SELECT {placeholders} WHERE {owned}",
            (*row.values(), *params),
        )
    if cursor.rowcount == 0:
        raise Forbidden("Only the owner or an admin can add documents to this knowledge base.")


def list_documents(kb_id: str) -> list[dict[str, Any]]:
    visible, params = security.visible_sql("kb")
    with connection() as conn:
        rows = conn.execute(
            f"""
            SELECT d.id, d.kb_id, d.filename, d.byte_size, d.chunk_count, d.created_at, d.source_url,
                   d.title, d.brief, d.reference, d.excerpt
            FROM documents d JOIN knowledge_bases kb ON kb.id = d.kb_id
            WHERE d.kb_id = ? AND {visible}
            ORDER BY d.created_at DESC
            """,
            (kb_id, *params),
        ).fetchall()
    return [dict(row) for row in rows]


def set_starters(kb_id: str, questions: str, key: str) -> None:
    """A cache, not user data, so anyone who can see the base may refresh it."""
    with connection() as conn:
        conn.execute("UPDATE knowledge_bases SET starters = ?, starters_key = ? WHERE id = ?", (questions, key, kb_id))


def document_excerpts(kb_id: str) -> list[dict[str, Any]]:
    """Every document's id, name and stored excerpt, oldest first."""
    with connection() as conn:
        rows = conn.execute(
            "SELECT id, filename, excerpt FROM documents WHERE kb_id = ? ORDER BY created_at, rowid", (kb_id,)
        ).fetchall()
    return [dict(row) for row in rows]


def set_description(kb_id: str, doc_id: str, fields: dict[str, str]) -> None:
    owned, params = _owned_kb(kb_id)
    with connection() as conn:
        conn.execute(
            f"UPDATE documents SET title = ?, brief = ?, reference = ? WHERE kb_id = ? AND id = ? AND {owned}",
            (fields["title"], fields["brief"], fields["reference"], kb_id, doc_id, *params),
        )


def set_excerpt(kb_id: str, doc_id: str, excerpt: str) -> None:
    owned, params = _owned_kb(kb_id)
    with connection() as conn:
        conn.execute(f"UPDATE documents SET excerpt = ? WHERE kb_id = ? AND id = ? AND {owned}", (excerpt, kb_id, doc_id, *params))


def delete_document(kb_id: str, doc_id: str) -> bool:
    owned, params = _owned_kb(kb_id)
    with connection() as conn:
        cursor = conn.execute(
            f"DELETE FROM documents WHERE kb_id = ? AND id = ? AND {owned}",
            (kb_id, doc_id, *params),
        )
    return cursor.rowcount > 0


def _with_count(row: sqlite3.Row) -> dict[str, Any]:
    data = dict(row)
    data["document_count"] = data.pop("document_count")
    return data
