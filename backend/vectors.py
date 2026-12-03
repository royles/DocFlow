"""Qdrant index. One collection per knowledge base.

The default client stores the index in the project data directory, so a
Cloudera AI Application does not need a separate Qdrant service. Set
QDRANT_URL to use a shared server instead.
"""

import os
import threading

from qdrant_client import QdrantClient
from qdrant_client.models import (
    Distance,
    FieldCondition,
    Filter,
    FilterSelector,
    MatchAny,
    MatchValue,
    PointStruct,
    SearchParams,
    VectorParams,
)

from backend import advanced
from backend.extract import describe
from backend.settings import data_dir

_DISTANCES = {
    "cosine": Distance.COSINE,
    "euclid": Distance.EUCLID,
    "dot": Distance.DOT,
}

_lock = threading.RLock()
_client: QdrantClient | None = None
_client_key: tuple[str, str] | None = None


def create_collection(name: str, dim: int, distance: str) -> None:
    with _lock:
        qdrant = _qdrant()
        existing = {item.name for item in qdrant.get_collections().collections}
        if name in existing:
            return
        qdrant.create_collection(
            collection_name=name,
            vectors_config=VectorParams(size=dim, distance=_DISTANCES[distance]),
        )


def drop_collection(name: str) -> None:
    with _lock:
        qdrant = _qdrant()
        existing = {item.name for item in qdrant.get_collections().collections}
        if name in existing:
            qdrant.delete_collection(name)


def upsert(collection: str, points: list[dict]) -> None:
    structs = [
        PointStruct(id=point["id"], vector=point["vector"], payload=point["payload"])
        for point in points
    ]
    with _lock:
        qdrant = _qdrant()
        for start in range(0, len(structs), 64):
            qdrant.upsert(collection_name=collection, points=structs[start : start + 64], wait=True)


def search(collection: str, vector: list[float], limit: int, nn_algorithm: str) -> list[dict]:
    # Embedded Qdrant always scans every vector, so the exact flag is only
    # sent to a remote server, where HNSW is the real index.
    params = SearchParams(exact=True) if nn_algorithm == "exact" and _remote() else None
    with _lock:
        response = _qdrant().query_points(
            collection_name=collection,
            query=vector,
            limit=limit,
            with_payload=True,
            search_params=params,
        )
    hits = []
    for point in response.points:
        payload = point.payload or {}
        hits.append(
            {**_hit(payload), "score": round(float(point.score), 4)}
        )
    return hits


def neighbours(collection: str, wanted: dict[str, list[int]]) -> list[dict]:
    """Chunks by document and index, such as the sections next to a retrieved one."""
    found = []
    for document_id, indexes in wanted.items():
        condition = Filter(
            must=[
                FieldCondition(key="document_id", match=MatchValue(value=document_id)),
                FieldCondition(key="chunk_index", match=MatchAny(any=indexes)),
            ]
        )
        with _lock:
            points, _ = _qdrant().scroll(collection_name=collection, scroll_filter=condition, limit=len(indexes), with_payload=True)
        for point in points:
            payload = point.payload or {}
            found.append(_hit(payload))
    return sorted(found, key=lambda item: (item["filename"], item["chunk_index"]))


def document_start(collection: str, document_id: str, count: int) -> list[dict]:
    """The first `count` stored chunks of a document, with their offsets in the file's text."""
    condition = Filter(
        must=[
            FieldCondition(key="document_id", match=MatchValue(value=document_id)),
            FieldCondition(key="chunk_index", match=MatchAny(any=list(range(count)))),
        ]
    )
    with _lock:
        points, _ = _qdrant().scroll(collection_name=collection, scroll_filter=condition, limit=count, with_payload=True)
    return [
        {
            "chunk_index": (point.payload or {}).get("chunk_index", 0),
            "char_start": (point.payload or {}).get("char_start"),
            "char_end": (point.payload or {}).get("char_end"),
            "text": (point.payload or {}).get("text", ""),
        }
        for point in points
    ]


def _hit(payload: dict) -> dict:
    """A stored chunk as the app passes it around, with where it sits in its file when known."""
    where = {key: payload[key] for key in ("page_start", "page_end", "line_start", "line_end") if key in payload}
    source = {"source_url": payload["source_url"]} if payload.get("source_url") else {}
    return {
        "document_id": payload.get("document_id", ""),
        "filename": payload.get("filename", ""),
        "chunk_index": payload.get("chunk_index", 0),
        "text": payload.get("text", ""),
        **where,
        **source,
        "location": describe(where),
    }


def delete_document(collection: str, document_id: str) -> None:
    selector = FilterSelector(
        filter=Filter(
            must=[FieldCondition(key="document_id", match=MatchValue(value=document_id))]
        )
    )
    with _lock:
        _qdrant().delete(collection_name=collection, points_selector=selector, wait=True)


def close_client() -> None:
    """Release the embedded index so tests can remove the data directory."""
    global _client, _client_key
    with _lock:
        if _client is not None:
            try:
                _client.close()
            except Exception:
                pass
        _client = None
        _client_key = None


def _remote() -> bool:
    return bool(advanced.get("qdrant_url"))


def _qdrant() -> QdrantClient:
    global _client, _client_key
    url = advanced.get("qdrant_url")
    api_key = advanced.get("qdrant_api_key") or None
    if url:
        key = ("url", url, api_key)
    else:
        path = data_dir() / "qdrant"
        path.mkdir(parents=True, exist_ok=True)
        key = ("path", str(path))
    if _client is not None and _client_key == key:
        return _client
    if _client is not None:
        try:
            _client.close()
        except Exception:
            pass
    if url:
        _client = QdrantClient(url=url, api_key=api_key, timeout=30)
    else:
        _client = QdrantClient(path=str(path), force_disable_check_same_thread=True)
    _client_key = key
    return _client
