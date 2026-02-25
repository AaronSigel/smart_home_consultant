# Эксплуатация и troubleshooting

## 1. Проверка состояния

Проверка backend:

```bash
curl http://localhost:8000/health
```

Проверка контейнеров:

```bash
docker compose ps
```

Логи backend:

```bash
docker compose logs -f backend
```

## 2. Типовые проблемы

### 2.1 Ошибка OpenRouter API

Симптомы:
- `/chat/message` возвращает ошибку или пустой ответ.

Проверка:
- задан ли `OPENROUTER_API_KEY`;
- корректен ли `OPENROUTER_MODEL`;
- есть ли исходящий доступ к `https://openrouter.ai`.

### 2.2 Нет результатов RAG

Симптомы:
- в ответе нет таблицы/источников, summary сообщает о нехватке данных.

Проверка:
1. выполнена ли индексация (`ingestion.py`);
2. существуют ли `data/devices.json` и `data/kb/*`;
3. доступен ли Qdrant (`http://localhost:6333`).

### 2.3 `/ingest/reindex` возвращает 503

Причина: backend не может подключиться к Qdrant.

Действия:
- убедиться, что сервис `qdrant` поднят;
- проверить `QDRANT_URL`.

### 2.4 Не генерируется отчёт

Важно: в `docker-compose.yml` каталог `data` примонтирован как read-only (`/app/data:ro`).

Последствие:
- `write_report` не сможет записать файл в `data/reports`.

Вариант решения:
- сделать mount для `/app/data` в режиме записи или
- отдельно примонтировать подпапку `reports` с правом записи.

### 2.5 Ошибка STT

Симптомы:
- `/chat/voice` возвращает `error`.

Проверка:
- существует ли модель `models/stt/Systran/faster-whisper-small`;
- корректен ли `MODELS_DIR`.

## 3. Режимы работы

- `DISABLE_AGENTS=1`: только direct LLM (без Planner/Analyst, таблица и отчёт обычно пустые).
- `DISABLE_AGENTS=0`: роутер выбирает между direct и pipeline.

## 4. Рекомендации по production-подготовке

1. Убрать `allow_origins=["*"]` и задать whitelist доменов.
2. Вынести секреты из `.env` в менеджер секретов.
3. Добавить аутентификацию на административные endpoint'ы (`/ingest/reindex`).
4. Настроить ротацию логов и мониторинг ошибок.
5. Ввести smoke-тест на `health + chat + qdrant` при деплое.
