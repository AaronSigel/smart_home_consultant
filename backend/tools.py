from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Iterable

from config import get_settings
from schemas import AssistantJsonPayload, SelectedDevice

# Ленивая загрузка модели STT
_stt_model = None


def _get_stt_model():
    global _stt_model
    if _stt_model is None:
        settings = get_settings()
        model_path = Path(settings.models_dir) / "stt" / "Systran" / "faster-whisper-small"
        if not model_path.exists():
            raise FileNotFoundError(f"Модель STT не найдена: {model_path}")
        from faster_whisper import WhisperModel
        _stt_model = WhisperModel(str(model_path), device="cpu", compute_type="int8")
    return _stt_model


def calc_budget(items: Iterable[SelectedDevice]) -> float:
    # Упрощённо: бюджет считается по полю price в каталоге, здесь просто сумма фиктивных значений
    total = 0.0
    for item in items:
        qty = item.qty or 1
        # Цена должна подтягиваться из каталога; здесь оставляем заглушку.
        total += 100.0 * qty
    return total


def write_report(format: str, payload: AssistantJsonPayload) -> str:
    settings = get_settings()
    reports_dir = Path(settings.data_dir) / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    filename = reports_dir / f"report_{id(payload)}.md"

    lines: list[str] = [
        "# Отчёт по подбору комплекта умного дома",
        "",
        "## Выбранные устройства",
    ]
    for d in payload.selected_devices:
        lines.append(f"- {d.device_id} x{d.qty or 1} ({d.role or 'роль не указана'})")
    lines.append("")
    lines.append("## Предположения")
    for a in payload.assumptions:
        lines.append(f"- {a}")
    lines.append("")
    lines.append("## Совместимость")
    for note in payload.compatibility_notes:
        lines.append(f"- {note.device_id}: {note.note}")

    filename.write_text("\n".join(lines), encoding="utf-8")
    # В Docker этот путь монтируется наружу через volume data/
    return str(filename)


def stt_transcribe(audio_bytes: bytes, suffix: str = ".webm") -> str:
    """
    Распознавание речи (STT) через faster-whisper. Принимает аудио (WAV, WebM, MP3 и др.).
    """
    model = _get_stt_model()
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as f:
        f.write(audio_bytes)
        path = f.name
    try:
        segments, _ = model.transcribe(path, language="ru")
        return " ".join(s.text for s in segments if s.text).strip() or ""
    finally:
        Path(path).unlink(missing_ok=True)


def tts_speak(text: str) -> bytes:
    """
    Инструмент TTS.
    Сейчас реализован как заглушка; в реальной версии должен вызывать локальную ONNX-модель.
    """
    return text.encode("utf-8")


def ocr_extract(image_bytes: bytes) -> str:
    """
    Извлечение текста с изображения (OCR). Требует Tesseract в системе.
    """
    try:
        from io import BytesIO
        from PIL import Image
        import pytesseract
        img = Image.open(BytesIO(image_bytes))
        text = pytesseract.image_to_string(img, lang="rus+eng")
        return (text or "").strip()
    except Exception as e:
        return f"[OCR недоступен: {e}. Установите Tesseract и добавьте русский язык.]"


def web_search(query: str, max_snippet_chars: int = 500) -> str:
    """
    Поиск в интернете (опционально). При WEB_SEARCH_ENABLED=1 использует
    DuckDuckGo Instant Answer API. Иначе возвращает пустую строку.
    """
    import os
    if not os.environ.get("WEB_SEARCH_ENABLED", "").strip().lower() in ("1", "true", "yes"):
        return ""
    try:
        import urllib.request
        import urllib.parse
        import json
        url = "https://api.duckduckgo.com/?q=" + urllib.parse.quote(query.strip()[:200]) + "&format=json"
        req = urllib.request.Request(url, headers={"User-Agent": "SmartHomeAssistant/1.0"})
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = resp.read().decode("utf-8", errors="replace")
        obj = json.loads(data)
        abstract = (obj.get("AbstractText") or "").strip()
        if abstract and len(abstract) > max_snippet_chars:
            abstract = abstract[:max_snippet_chars] + "..."
        return abstract
    except Exception:
        return ""
