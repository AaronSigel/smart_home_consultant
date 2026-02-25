from __future__ import annotations

import json
from pathlib import Path

from qdrant_client import QdrantClient
from qdrant_client.http import models as qmodels

from config import get_settings
from embedding import embed
from schemas import Device

# Расширения документов базы знаний (включая .md из build_rag_corpus)
KB_EXTENSIONS = {".txt", ".pdf", ".html", ".htm", ".md"}


def _client() -> QdrantClient:
    settings = get_settings()
    return QdrantClient(url=settings.qdrant_url)


def create_collections() -> None:
    """
    Создаёт (если нужно) коллекции device_cards и kb_chunks в Qdrant.
    Для прототипа используем text-based search, поэтому храним только payload.
    """
    settings = get_settings()
    client = _client()

    for name in (settings.qdrant_collection_devices, settings.qdrant_collection_kb):
        if name in [c.name for c in client.get_collections().collections]:
            continue
        client.create_collection(
            collection_name=name,
            vectors_config=qmodels.VectorParams(
                size=384,
                distance=qmodels.Distance.COSINE,
            ),
        )


def _device_to_text(dev: Device) -> str:
    """Текстовое представление карточки устройства для эмбеддинга."""
    parts = [
        dev.vendor,
        dev.model,
        dev.category,
        dev.protocol,
        dev.ecosystem,
        dev.connectivity or "",
        dev.power or "",
        " ".join(dev.features),
        " ".join(dev.constraints),
    ]
    return " ".join(p for p in parts if p).strip() or dev.device_id


def load_devices(devices_path: Path) -> None:
    settings = get_settings()
    client = _client()

    raw = json.loads(devices_path.read_text(encoding="utf-8"))
    devices: list[Device] = [Device(**item) for item in raw]

    texts = [_device_to_text(dev) for dev in devices]
    vectors = embed(texts, prefix="passage") if texts else []

    points: list[qmodels.PointStruct] = []
    for idx, dev in enumerate(devices):
        payload = dev.model_dump()
        vec = vectors[idx] if idx < len(vectors) else [0.0] * 384
        points.append(
            qmodels.PointStruct(
                id=idx,
                vector=vec,
                payload=payload,
            )
        )

    client.upsert(
        collection_name=settings.qdrant_collection_devices,
        points=points,
    )


def _extract_text(path: Path) -> str:
    """Извлекает текст из файла по расширению (.txt, .pdf, .html, .md)."""
    suffix = path.suffix.lower()
    if suffix == ".txt" or suffix == ".md":
        return path.read_text(encoding="utf-8", errors="replace")
    if suffix == ".pdf":
        import fitz
        doc = fitz.open(path)
        parts = [page.get_text() for page in doc]
        doc.close()
        return "\n".join(parts)
    if suffix in (".html", ".htm"):
        from bs4 import BeautifulSoup
        raw = path.read_text(encoding="utf-8", errors="replace")
        soup = BeautifulSoup(raw, "html.parser")
        return soup.get_text(separator="\n", strip=True)
    return ""


def load_kb_texts(kb_dir: Path) -> None:
    """
    Загружает и индексирует документы из kb_dir рекурсивно (docs/, catalogs/ и т.д.).
    Поддерживаются расширения: .txt, .pdf, .html, .htm, .md.
    """
    settings = get_settings()
    client = _client()

    chunks_payloads: list[tuple[str, dict]] = []
    paths = sorted(
        p for p in kb_dir.rglob("*")
        if p.is_file() and p.suffix.lower() in KB_EXTENSIONS
    )
    for path in paths:
        text = _extract_text(path)
        if not text.strip():
            continue
        chunks = _chunk_with_overlap(text, max_chars=800, overlap=100)
        # doc_id — относительный путь без расширения для однозначности
        doc_id = str(path.relative_to(kb_dir)).replace(path.suffix, "")
        for chunk_id, chunk in enumerate(chunks):
            payload = {
                "doc_id": doc_id,
                "chunk_id": f"{chunk_id}",
                "text": chunk,
                "topic": None,
                "tags": [],
                "source_ref": str(path),
            }
            chunks_payloads.append((chunk, payload))

    if not chunks_payloads:
        return

    texts = [c[0] for c in chunks_payloads]
    vectors = embed(texts, prefix="passage")

    points: list[qmodels.PointStruct] = []
    for idx, (chunk, payload) in enumerate(chunks_payloads):
        # Идентификатор точки: без слешей, чтобы не ломать Qdrant
        point_id = f"{payload['doc_id'].replace('/', '_')}-{payload['chunk_id']}"
        vec = vectors[idx] if idx < len(vectors) else [0.0] * 384
        points.append(
            qmodels.PointStruct(
                id=point_id,
                vector=vec,
                payload=payload,
            )
        )

    client.upsert(
        collection_name=settings.qdrant_collection_kb,
        points=points,
    )


def _simple_chunk(text: str, max_chars: int) -> list[str]:
    chunks: list[str] = []
    start = 0
    while start < len(text):
        end = min(len(text), start + max_chars)
        chunks.append(text[start:end])
        start = end
    return chunks


def _chunk_with_overlap(text: str, max_chars: int = 800, overlap: int = 100) -> list[str]:
    """
    Разбивает текст на чанки с перекрытием для сохранения контекста на границах.
    """
    if overlap >= max_chars:
        overlap = max(0, max_chars // 4)
    chunks: list[str] = []
    start = 0
    while start < len(text):
        end = min(len(text), start + max_chars)
        chunks.append(text[start:end])
        start = end - overlap
        if start >= len(text):
            break
    return chunks


def run_ingestion() -> None:
    settings = get_settings()
    data_dir = Path(settings.data_dir)
    devices_path = data_dir / "devices.json"
    kb_dir = data_dir / "kb"

    if not devices_path.exists():
        raise FileNotFoundError(f"Не найден {devices_path}")

    create_collections()
    load_devices(devices_path)
    if kb_dir.exists():
        load_kb_texts(kb_dir)


if __name__ == "__main__":
    run_ingestion()

