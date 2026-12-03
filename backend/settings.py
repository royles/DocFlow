"""Paths and environment for a Cloudera AI project."""

import logging
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

PREFIX = "DOCFLOW_"
LEGACY_PREFIX = "RAGFLOW_"


def adopt_legacy_env() -> list[str]:
    """Copy each RAGFLOW_* variable to its DOCFLOW_* name when that is unset.

    Deployments made before the rename keep working. Returns the names adopted.
    """
    adopted = []
    for name, value in list(os.environ.items()):
        if name.startswith(LEGACY_PREFIX):
            new = PREFIX + name[len(LEGACY_PREFIX):]
            if new not in os.environ:
                os.environ[new] = value
                adopted.append(new)
    if adopted:
        logging.getLogger("docflow").warning(
            "RAGFLOW_* variables are deprecated; rename them to %s.", ", ".join(sorted(adopted))
        )
    return adopted


adopt_legacy_env()


def data_dir() -> Path:
    """Directory for the SQLite catalog and the embedded Qdrant index."""
    raw = os.environ.get("DOCFLOW_DATA_DIR", "data").strip() or "data"
    path = Path(raw)
    if not path.is_absolute():
        path = ROOT / path
    path.mkdir(parents=True, exist_ok=True)
    return path


def max_chunks() -> int:
    """Most chunks one upload may produce. 0 means no limit."""
    from backend import advanced

    return advanced.get("max_chunks")


def sample_path() -> Path:
    return ROOT / "samples" / "handbook.txt"


def audit_retention_days() -> int:
    """Days to keep answers in the audit log. 0 keeps them all."""
    from backend import advanced

    return advanced.get("audit_retention_days")


def max_upload_bytes() -> int:
    """Largest file one upload may carry, in bytes. 0 means no limit."""
    from backend import advanced

    return advanced.get("max_upload_mb") * 1024 * 1024
