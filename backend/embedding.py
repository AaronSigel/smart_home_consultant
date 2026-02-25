"""
Модуль эмбеддингов для RAG. Использует multilingual-e5-small с префиксами query/passage.
"""
from __future__ import annotations

from pathlib import Path

from config import get_settings

# Ленивая загрузка модели
_encoder = None


def _get_encoder():
    global _encoder
    if _encoder is None:
        settings = get_settings()
        model_path = Path(settings.models_dir) / "embeddings" / "intfloat" / "multilingual-e5-small"
        try:
            from sentence_transformers import SentenceTransformer
            _encoder = SentenceTransformer(str(model_path))
        except Exception as e:
            raise RuntimeError(f"Не удалось загрузить модель эмбеддингов из {model_path}: {e}") from e
    return _encoder


def embed(texts: list[str], prefix: str = "passage") -> list[list[float]]:
    """
    Возвращает векторы эмбеддингов для списка текстов.
    prefix: "query" для запроса, "passage" для документов (E5).
    """
    if not texts:
        return []
    encoder = _get_encoder()
    # E5 рекомендует префиксы "query: " и "passage: "
    prefixed = [f"{prefix}: {t}" for t in texts]
    vectors = encoder.encode(prefixed, convert_to_numpy=True, normalize_embeddings=True)
    return vectors.tolist()


def embed_query(query: str) -> list[float]:
    """Вектор для одного поискового запроса (prefix query)."""
    return embed([query], prefix="query")[0]
