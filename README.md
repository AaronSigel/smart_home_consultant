# Smart Home Consultant

AI-консультант по подбору устройств умного дома на базе LLM + RAG + агентного пайплайна.

Проект включает:
- `backend` (FastAPI): чат API, маршрутизация запросов, агенты, RAG, STT, генерация отчётов.
- `web` (Nginx + статический фронтенд): чат-интерфейс с текстовым/голосовым вводом, TTS и просмотром структурированных данных.
- `qdrant`: векторная база для коллекций `device_cards` и `kb_chunks`.

## Документация

- [Быстрый старт и запуск](docs/setup.md)
- [Архитектура и поток обработки](docs/architecture.md)
- [API и контракты](docs/api.md)
- [Данные и индексация](docs/data-and-ingestion.md)
- [Эксплуатация и troubleshooting](docs/operations.md)

## Быстрый старт (Docker)

1. Подготовьте `.env` (минимум `OPENROUTER_API_KEY`).
2. Запустите стек:

```bash
docker compose up --build
```

3. Проверьте сервисы:
- Web UI: `http://localhost:8080`
- Backend API: `http://localhost:8000`
- Qdrant: `http://localhost:6333`

Важно: перед первым полноценным использованием выполните индексацию данных, см. [docs/data-and-ingestion.md](docs/data-and-ingestion.md).

## Ключевые возможности

- Семантический поиск по каталогу устройств и справочным документам.
- Роутер режимов ответа: direct LLM или агентный pipeline (Planner -> Analyst).
- Структурированный ответ: `summary + table + json + report_path`.
- Голосовой ввод (`/chat/voice`) и браузерный TTS.
- Переиндексация через API (`/ingest/reindex`).

## Технические требования

- Docker + Docker Compose.
- Для локального запуска backend без Docker: Python 3.11.
- Локальные модели в `models/`:
  - `embeddings/intfloat/multilingual-e5-small`
  - `stt/Systran/faster-whisper-small`

## Безопасность

- Не храните реальные токены в репозитории.
- Используйте отдельный `.env` для локального окружения и CI/CD.
- Если ключи уже были скомпрометированы, выпустите новые и отзовите старые.
