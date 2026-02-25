from functools import lru_cache
from pydantic import BaseModel
import os


class Settings(BaseModel):
    openrouter_api_key: str | None = None
    openrouter_model: str = "openrouter/auto"
    qdrant_url: str = "http://qdrant:6333"
    qdrant_collection_devices: str = "device_cards"
    qdrant_collection_kb: str = "kb_chunks"
    data_dir: str = "/app/data"
    models_dir: str = "/app/models"
    disable_agents: bool = False


@lru_cache
def get_settings() -> Settings:
    # Простейшая загрузка из env без python-dotenv, чтобы не тянуть файлы .env
    return Settings(
        openrouter_api_key=os.getenv("OPENROUTER_API_KEY"),
        openrouter_model=os.getenv("OPENROUTER_MODEL", "openrouter/auto"),
        qdrant_url=os.getenv("QDRANT_URL", "http://qdrant:6333"),
        qdrant_collection_devices=os.getenv(
            "QDRANT_COLLECTION_DEVICES", "device_cards"
        ),
        qdrant_collection_kb=os.getenv("QDRANT_COLLECTION_KB", "kb_chunks"),
        data_dir=os.getenv("DATA_DIR", "/app/data"),
        models_dir=os.getenv("MODELS_DIR", "/app/models"),
        disable_agents=os.getenv("DISABLE_AGENTS", "").lower() in ("1", "true", "yes"),
    )

