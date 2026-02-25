from __future__ import annotations

import gc
import hashlib
import json
import logging
from pathlib import Path

from qdrant_client import QdrantClient
from qdrant_client.http import models as qmodels

from config import get_settings
from embedding import embed
from schemas import Device

logger = logging.getLogger("smart_home_backend")

# Размер батча для эмбеддингов и upsert KB (снижает риск OOM)
KB_BATCH_SIZE = 128

# Расширения документов базы знаний (включая .md из build_rag_corpus)
KB_EXTENSIONS = {".txt", ".pdf", ".html", ".htm", ".md"}

# Максимальный размер файла для извлечения текста (байт), чтобы избежать OOM на больших PDF
MAX_FILE_SIZE_BYTES = 10 * 1024 * 1024  # 10 MB

# Максимальная длина чанка в символах (ограничивает размер для эмбеддинга и payload)
MAX_CHUNK_CHARS = 800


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


def is_vector_db_empty() -> bool:
    """
    Возвращает True, если коллекции отсутствуют или обе коллекции пусты (0 точек).
    При ошибке подключения к Qdrant возвращает False (индексацию не запускаем).
    """
    try:
        settings = get_settings()
        client = _client()
        names = [c.name for c in client.get_collections().collections]
        if settings.qdrant_collection_devices not in names or settings.qdrant_collection_kb not in names:
            return True
        n_dev = client.count(settings.qdrant_collection_devices).count
        n_kb = client.count(settings.qdrant_collection_kb).count
        return (n_dev == 0 and n_kb == 0)
    except Exception:
        return False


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
    logger.info("Устройства: загрузка %s карточек", len(devices))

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
    try:
        size = path.stat().st_size
    except OSError as e:
        raise ValueError(f"не удалось прочитать размер файла: {e}") from e
    if size > MAX_FILE_SIZE_BYTES:
        raise ValueError(f"файл слишком большой ({size} байт, лимит {MAX_FILE_SIZE_BYTES})")

    suffix = path.suffix.lower()
    if suffix == ".txt" or suffix == ".md":
        return path.read_text(encoding="utf-8", errors="replace")
    if suffix == ".pdf":
        import fitz
        doc = fitz.open(path)
        try:
            parts = [page.get_text() for page in doc]
            return "\n".join(parts)
        finally:
            doc.close()
    if suffix in (".html", ".htm"):
        from bs4 import BeautifulSoup
        raw = path.read_text(encoding="utf-8", errors="replace")
        soup = BeautifulSoup(raw, "html.parser")
        return soup.get_text(separator="\n", strip=True)
    return ""


def _kb_point_id(doc_id: str, chunk_id: str) -> int:
    """Стабильный целочисленный id точки по doc_id и chunk_id (Qdrant принимает int или UUID)."""
    h = hashlib.sha256(f"{doc_id}\0{chunk_id}".encode()).hexdigest()
    return int(h[:15], 16)  # 60 бит, чтобы поместиться в 64-bit signed


def load_kb_texts(kb_dir: Path) -> None:
    """
    Загружает и индексирует документы из kb_dir рекурсивно (docs/, catalogs/ и т.д.).
    Поддерживаются расширения: .txt, .pdf, .html, .htm, .md.
    Обработка по файлам и батчам без накопления всех чанков в памяти (снижает OOM).
    """
    settings = get_settings()
    client = _client()

    paths = sorted(
        p for p in kb_dir.rglob("*")
        if p.is_file() and p.suffix.lower() in KB_EXTENSIONS
    )
    if not paths:
        logger.info("KB: каталог %s не содержит подходящих файлов", kb_dir)
        return

    total_points = 0
    overlap = min(50, MAX_CHUNK_CHARS // 4)

    for path in paths:
        try:
            text = _extract_text(path)
        except Exception as e:
            logger.warning("KB: пропуск файла %s: %s", path, e)
            continue
        if not text.strip():
            continue

        chunks = _chunk_with_overlap(text, max_chars=MAX_CHUNK_CHARS, overlap=overlap)
        doc_id = path.relative_to(kb_dir).with_suffix("").as_posix()
        batch: list[tuple[str, dict]] = []
        for chunk_id, chunk in enumerate(chunks):
            chunk = chunk[:MAX_CHUNK_CHARS]
            payload = {
                "doc_id": doc_id,
                "chunk_id": f"{chunk_id}",
                "text": chunk,
                "topic": None,
                "tags": [],
                "source_ref": str(path),
            }
            batch.append((chunk, payload))
            if len(batch) < KB_BATCH_SIZE:
                continue

            texts = [c[0] for c in batch]
            try:
                vectors = embed(texts, prefix="passage")
            except Exception as e:
                logger.exception("KB: ошибка эмбеддинга файл %s батч %s-%s", path.name, chunk_id - len(batch) + 1, chunk_id + 1)
                raise
            points: list[qmodels.PointStruct] = []
            for idx, (chunk, payload) in enumerate(batch):
                point_id = _kb_point_id(payload["doc_id"], payload["chunk_id"])
                vec = vectors[idx] if idx < len(vectors) else [0.0] * 384
                points.append(
                    qmodels.PointStruct(
                        id=point_id,
                        vector=vec,
                        payload=payload,
                    )
                )
            try:
                client.upsert(
                    collection_name=settings.qdrant_collection_kb,
                    points=points,
                )
            except Exception as e:
                logger.exception("KB: ошибка upsert файл %s батч %s-%s: %s", path.name, chunk_id - len(batch) + 1, chunk_id + 1, e)
                raise
            total_points += len(points)
            batch.clear()

        if batch:
            texts = [c[0] for c in batch]
            try:
                vectors = embed(texts, prefix="passage")
            except Exception as e:
                logger.exception("KB: ошибка эмбеддинга файл %s финальный батч", path.name)
                raise
            points: list[qmodels.PointStruct] = []
            for idx, (chunk, payload) in enumerate(batch):
                point_id = _kb_point_id(payload["doc_id"], payload["chunk_id"])
                vec = vectors[idx] if idx < len(vectors) else [0.0] * 384
                points.append(
                    qmodels.PointStruct(
                        id=point_id,
                        vector=vec,
                        payload=payload,
                    )
                )
            try:
                client.upsert(
                    collection_name=settings.qdrant_collection_kb,
                    points=points,
                )
            except Exception as e:
                logger.exception("KB: ошибка upsert файл %s финальный батч: %s", path.name, e)
                raise
            total_points += len(points)
            batch.clear()

    logger.info("KB: индексация завершена, записано %s точек из %s файлов", total_points, len(paths))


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
        if end >= len(text):
            break
        start = end - overlap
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
    gc.collect()
    if kb_dir.exists():
        logger.info("Запуск индексации базы знаний: %s", kb_dir)
        load_kb_texts(kb_dir)
    else:
        logger.info("Каталог KB отсутствует: %s", kb_dir)


if __name__ == "__main__":
    run_ingestion()
