# Данные и индексация

## Структура данных

Корпус хранится в каталоге `data/`:

- `data/devices.json` — каталог устройств (структурированные карточки).
- `data/kb/` — документы базы знаний (`.txt`, `.pdf`, `.html`, `.htm`, `.md`).

## Формат карточки устройства

Минимально используемые поля (см. `backend/schemas.py`):
- `device_id`, `vendor`, `model`, `category`
- `protocol`, `ecosystem`
- `hub_required`, `hub_list`
- `connectivity`, `power`
- `features[]`, `constraints[]`
- `source_refs[]`, `price`

## Индексация (ingestion)

Скрипт: `backend/ingestion.py`.

Что делает:
1. Создаёт коллекции Qdrant при необходимости:
- `device_cards`
- `kb_chunks`
2. Индексирует `devices.json` как векторные точки устройства.
3. Рекурсивно проходит `data/kb/`, извлекает текст, чанкует и индексирует в `kb_chunks`.

Особенности:
- размер вектора: `384`
- дистанция: `cosine`
- чанкинг KB: до `800` символов + перекрытие
- ограничение размера файла для KB: `10 MB`
- батч KB-эмбеддинга: `128`

## Запуск индексации

Из контейнера:

```bash
docker compose exec backend python -c "from ingestion import run_ingestion; run_ingestion()"
```

Локально:

```bash
cd backend
QDRANT_URL=http://localhost:6333 DATA_DIR=../data MODELS_DIR=../models python ingestion.py
```

## Автогенерация devices.json

Скрипт `backend/build_devices_json.py` формирует `data/devices.json` из содержимого `data/kb`:
- Zigbee2MQTT markdown-карточки
- Z-Wave markdown-каталог

Примеры:

```bash
python backend/build_devices_json.py
python backend/build_devices_json.py /abs/path/to/data
```

## Сбор корпуса из внешних источников

Утилита `build_rag_corpus.py` помогает наполнить `data/kb`:
- docs (crawl/sitemap)
- zigbee-herdsman-converters каталог
- @zwave-js/config каталог

Пример:

```bash
python build_rag_corpus.py all --out data/kb --zhc-ref v26.10.0 --zwave-version 15.2.1 --max-pages 400 --max-devices 3000
```

После сборки корпуса выполните:
1. `python backend/build_devices_json.py`
2. индексацию `ingestion.py`
