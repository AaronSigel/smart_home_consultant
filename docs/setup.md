# Быстрый старт и запуск

## 1. Предварительные требования

- Docker Engine 24+ (или совместимая версия)
- Docker Compose V2
- 6+ ГБ RAM (желательно больше для моделей/индексации)

## 2. Переменные окружения

Файл `.env` читается сервисом `backend` из `docker-compose.yml`.

Минимально обязательные переменные:
- `OPENROUTER_API_KEY` — ключ доступа к OpenRouter.

Основные переменные (используются в коде):
- `OPENROUTER_MODEL` (default: `openrouter/auto`)
- `QDRANT_URL` (default: `http://qdrant:6333`)
- `QDRANT_COLLECTION_DEVICES` (default: `device_cards`)
- `QDRANT_COLLECTION_KB` (default: `kb_chunks`)
- `DATA_DIR` (default: `/app/data`)
- `MODELS_DIR` (default: `/app/models`)
- `DISABLE_AGENTS` (`1/true/yes` отключает planner/analyst и оставляет direct LLM)
- `WEB_SEARCH_ENABLED` (`1/true/yes` включает web_search fallback)

## 3. Запуск в Docker Compose

```bash
docker compose up --build
```

Сервисы:
- Frontend: `http://localhost:8080`
- Backend: `http://localhost:8000`
- Qdrant: `http://localhost:6333`

Проверка здоровья backend:

```bash
curl http://localhost:8000/health
```

Ожидаемый ответ:

```json
{"status":"ok"}
```

## 4. Индексация данных

Перед рабочим использованием необходимо создать/обновить индекс.

Вариант A (из контейнера):

```bash
docker compose exec backend python -c "from ingestion import run_ingestion; run_ingestion()"
```

Вариант B (локально из репозитория):

```bash
cd backend
QDRANT_URL=http://localhost:6333 DATA_DIR=../data MODELS_DIR=../models python ingestion.py
```

## 5. Локальный запуск backend (без Docker)

```bash
cd backend
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
export OPENROUTER_API_KEY=... \
       QDRANT_URL=http://localhost:6333 \
       DATA_DIR=../data \
       MODELS_DIR=../models
uvicorn main:app --host 0.0.0.0 --port 8000
```

Frontend можно открыть через Docker (`web` сервис) или любым статическим сервером.
