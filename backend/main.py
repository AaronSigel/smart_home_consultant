from fastapi import FastAPI, File, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi import HTTPException
import logging
import uuid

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


@app.get("/health")
async def health_check():
    return {"status": "ok"}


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
    Точка входа веб-чата. При наличии image_base64 выполняется OCR и контекст добавляется к сообщению.
    """
    trace_id = str(uuid.uuid4())
    logger.info("Incoming chat request trace_id=%s", trace_id)
    if request.image_base64:
        import base64
        from tools import ocr_extract
        try:
            image_bytes = base64.b64decode(request.image_base64)
            ocr_text = ocr_extract(image_bytes)
            request = ChatRequest(
                message=f"Контекст с изображения: {ocr_text}\n\nВопрос пользователя: {request.message}",
                history=request.history,
                image_base64=None,
            )
        except Exception as e:
            logger.warning("OCR failed: %s", e)
            request = ChatRequest(
                message=f"[Не удалось распознать изображение: {e}] {request.message}",
                history=request.history,
                image_base64=None,
            )
    response = await handle_chat(request)
    logger.info("Outgoing chat response trace_id=%s", trace_id)
    return response


