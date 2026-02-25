from fastapi import FastAPI, File, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi import HTTPException
import logging
import uuid
import asyncio

from schemas import ChatRequest, ChatResponse
from agents import handle_chat
from pathlib import Path

from config import get_settings
from tools import stt_transcribe


logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("smart_home_backend")


app = FastAPI(title="Smart Home Assistant Backend")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# Флаг занятости переиндексации по команде (защита от параллельных запусков)
_reindex_in_progress = False


def _run_reindex_sync() -> tuple[bool, str]:
    """Запускает полную переиндексацию. Возвращает (успех, сообщение)."""
    global _reindex_in_progress
    try:
        from ingestion import run_ingestion
        run_ingestion()
        return True, "Индекс базы знаний обновлён."
    except FileNotFoundError as e:
        return False, f"Файлы не найдены: {e}"
    except Exception as e:
        logger.exception("Ошибка переиндексации по команде")
        err_msg = str(e).lower()
        if "connection refused" in err_msg or "errno 111" in err_msg:
            return False, "Векторная БД (Qdrant) недоступна. Проверьте, что сервис Qdrant запущен и доступен по адресу из QDRANT_URL."
        return False, str(e)
    finally:
        _reindex_in_progress = False


@app.get("/health")
async def health_check():
    return {"status": "ok"}


@app.post("/ingest/reindex")
async def reindex_on_demand():
    """
    Обновление индексации базы знаний по команде (устройства + документы из data/kb).
    Запускается в фоне; повторный вызов во время выполнения возвращает 409.
    """
    global _reindex_in_progress
    if _reindex_in_progress:
        raise HTTPException(
            status_code=409,
            detail="Переиндексация уже выполняется. Дождитесь завершения.",
        )
    _reindex_in_progress = True
    loop = asyncio.get_event_loop()
    success, message = await loop.run_in_executor(None, _run_reindex_sync)
    if not success:
        if "Qdrant" in message or "недоступна" in message:
            raise HTTPException(status_code=503, detail=message)
        raise HTTPException(status_code=500, detail=message)
    return {"status": "ok", "message": message}


@app.get("/reports/{filename}")
def download_report(filename: str):
    """Отдаёт сгенерированный отчёт по имени файла (только из data/reports)."""
    if "/" in filename or "\\" in filename or filename.startswith("."):
        raise HTTPException(status_code=404, detail="Not found")
    settings = get_settings()
    path = Path(settings.data_dir) / "reports" / filename
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Report not found")
    return FileResponse(path, filename=filename, media_type="text/markdown")


@app.post("/chat/voice")
async def chat_voice(audio: UploadFile = File(...)):
    """
    Голосовой ввод: принимает аудиофайл (WAV), возвращает распознанный текст.
    """
    trace_id = str(uuid.uuid4())
    logger.info("Incoming voice request trace_id=%s", trace_id)
    try:
        body = await audio.read()
        suffix = Path(audio.filename or "").suffix or ".webm"
        if not suffix.startswith("."):
            suffix = "." + suffix
        text = stt_transcribe(body, suffix=suffix)
        logger.info("Voice transcribed trace_id=%s", trace_id)
        return {"text": text}
    except Exception as e:
        logger.exception("Voice transcription failed trace_id=%s", trace_id)
        return {"text": "", "error": str(e)}


@app.post("/chat/message", response_model=ChatResponse)
async def chat_message(request: ChatRequest):
    """
    Точка входа веб-чата.
    """
    trace_id = str(uuid.uuid4())
    logger.info("Incoming chat request trace_id=%s", trace_id)
    response = await handle_chat(request)
    logger.info("Outgoing chat response trace_id=%s", trace_id)
    return response


