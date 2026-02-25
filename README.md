# AI-ассистент умного дома

Прототип ассистента по подбору устройств умного дома: чат (текст/голос/изображение), RAG по предзагруженному корпусу, два агента и инструменты. Подробное ТЗ — [TODO.md](TODO.md).

## Запуск (Docker Compose)

```bash
docker compose up --build
```

* Backend: http://localhost:8000  
* Веб-чат: http://localhost:8080  
* Qdrant: http://localhost:6333  

В `.env` задайте `OPENROUTER_API_KEY` (и при необходимости `OPENROUTER_MODEL`).

## Подготовка данных и индексация

Перед первым использованием чата нужно подготовить корпус и проиндексировать его (один раз, с хоста или из контейнера).

1. **Структура данных**
   * `data/devices.json` — каталог устройств (обязательно). Формат: JSON-массив карточек с полями из ТЗ (device_id, vendor, model, category, protocol, ecosystem, hub_required, connectivity, power, features, constraints, source_refs, price).
   * Автогенерация каталога из базы знаний: если в `data/kb/` уже есть документы Zigbee2MQTT (`docs/.../devices/*.html.md`) и/или Z-Wave (`catalogs/zwave/**/*.md`), можно сгенерировать `data/devices.json` скриптом:
     ```bash
     python backend/build_devices_json.py
     ```
     Скрипт парсит .md и заполняет каталог; при необходимости путь к данным можно передать аргументом: `python backend/build_devices_json.py /path/to/data`.
   * `data/kb/` — справочные документы: положите сюда файлы **.txt**, **.pdf**, **.html** (протоколы, совместимость, FAQ и т.п.). Имя файла без расширения используется как doc_id.

2. **Индексация (офлайн)**  
   Запуск с хоста (при установленном Python и зависимостях из `backend/requirements.txt`):
   ```bash
   cd backend
   export QDRANT_URL=http://localhost:6333 DATA_DIR=./data MODELS_DIR=../models
   python ingestion.py
   ```
   Либо из контейнера (после `docker compose up`):
   ```bash
   docker compose exec backend python -c "
   from ingestion import run_ingestion
   run_ingestion()
   "
   ```
   При этом создаются/обновляются коллекции в Qdrant и заполняются эмбеддингами (модель из `models/embeddings/...`). Модели должны быть доступны: при запуске через Docker папка `./models` монтируется в контейнер (`MODELS_DIR=/app/models`).

## Модели

* **Эмбеддинги:** `models/embeddings/intfloat/multilingual-e5-small` — используется при индексации и при семантическом поиске.
* **STT:** `models/stt/Systran/faster-whisper-small` — голосовой ввод в чат (endpoint `/chat/voice`).

Убедитесь, что каталог `models/` заполнен (например, скриптом загрузки по `models/manifest.json`) до запуска индексации и чата.

## OCR (изображения в чате)

Загрузка изображения в чат и вопросы по нему поддерживаются. OCR выполняется через Tesseract (pytesseract). Для работы установите Tesseract и русский язык (в Docker-образ backend при необходимости добавьте установку `tesseract-ocr` и `tesseract-ocr-rus`).
