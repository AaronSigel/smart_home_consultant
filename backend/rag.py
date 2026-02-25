from __future__ import annotations

from qdrant_client import QdrantClient
from qdrant_client.http import models as qmodels

from config import get_settings
from embedding import embed_query
from query_normalizer import normalize_query_for_search
from schemas import Device, KbChunk, RetrievedContext


def _client() -> QdrantClient:
    settings = get_settings()
    return QdrantClient(url=settings.qdrant_url)


def _build_filter(filters: dict | None) -> qmodels.Filter | None:
    if not filters:
        return None
    must: list[qmodels.FieldCondition] = []
    for key, value in filters.items():
        must.append(qmodels.FieldCondition(key=key, match=qmodels.MatchValue(value=value)))
    return qmodels.Filter(must=must)


def rag_search(query: str, filters: dict | None = None, limit: int = 10) -> list[RetrievedContext]:
    """
    Семантический поиск по двум коллекциям: device_cards и kb_chunks.
    Запрос нормализуется (синонимы протоколов/категорий) перед эмбеддингом.
    """
    settings = get_settings()
    client = _client()
    flt = _build_filter(filters)
    normalized = normalize_query_for_search(query)
    query_vector = embed_query(normalized)

    results: list[RetrievedContext] = []

    for kind, collection in (("device", settings.qdrant_collection_devices), ("kb", settings.qdrant_collection_kb)):
        try:
            search_res = client.search(
                collection_name=collection,
                query_vector=query_vector,
                limit=limit,
                query_filter=flt,
            )
        except Exception:
            continue

        for pt in search_res:
            payload = pt.payload or {}
            if kind == "device":
                device = Device(**payload)
                results.append(
                    RetrievedContext(
                        kind="device",
                        score=pt.score or 0.0,
                        device=device,
                    )
                )
            else:
                kb = KbChunk(
                    doc_id=str(payload.get("doc_id", "")),
                    chunk_id=str(payload.get("chunk_id", "")),
                    text=str(payload.get("text", "")),
                    topic=payload.get("topic"),
                    tags=payload.get("tags", []),
                    source_ref=payload.get("source_ref"),
                )
                results.append(
                    RetrievedContext(
                        kind="kb",
                        score=pt.score or 0.0,
                        kb_chunk=kb,
                    )
                )

    results.sort(key=lambda r: r.score, reverse=True)
    return results[:limit]

