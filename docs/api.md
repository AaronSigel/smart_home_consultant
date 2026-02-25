# API и контракты

Базовый URL (локально): `http://localhost:8000`

## GET /health

Проверка доступности сервиса.

Пример:

```bash
curl http://localhost:8000/health
```

Ответ:

```json
{"status":"ok"}
```

## POST /chat/message

Точка входа чата.

Request body:

```json
{
  "message": "Подбери датчики движения под Zigbee",
  "history": [
    {"role": "user", "content": "Мне нужен умный дом"},
    {"role": "assistant", "content": "Уточните протокол"}
  ]
}
```

`history` опционален, но рекомендуется для контекста диалога.

Response body:

```json
{
  "summary": "...",
  "table": [
    {
      "device": "Aqara P1",
      "role": "sensor",
      "reason": "Подходит по протоколу/экосистеме (по данным корпуса).",
      "constraints": "..."
    }
  ],
  "json": {
    "selected_devices": [
      {"device_id": "zigbee_Aqara_P1", "qty": 1, "role": "sensor"}
    ],
    "assumptions": [],
    "compatibility_notes": [],
    "estimated_budget": 100.0,
    "sources": [{"doc_id": "...", "chunk_id": "..."}]
  },
  "report_path": "/reports/report_xxx.md"
}
```

## POST /chat/voice

Принимает аудиофайл и возвращает распознанный текст.

`multipart/form-data`:
- поле `audio`: бинарный файл (например, `audio.webm`, `audio.wav`).

Пример:

```bash
curl -X POST http://localhost:8000/chat/voice \
  -F "audio=@sample.webm"
```

Ответ:

```json
{"text":"распознанный текст"}
```

При ошибке:

```json
{"text":"","error":"..."}
```

## POST /ingest/reindex

Запускает полную переиндексацию корпуса.

Пример:

```bash
curl -X POST http://localhost:8000/ingest/reindex
```

Успешно:

```json
{"status":"ok","message":"Индекс базы знаний обновлён."}
```

Ошибки:
- `409`: переиндексация уже идёт.
- `503`: недоступен Qdrant.
- `500`: прочие ошибки индексации.

## GET /reports/{filename}

Скачивание сгенерированного markdown-отчёта из `data/reports`.

Пример:

```bash
curl -OJ http://localhost:8000/reports/report_123.md
```

## Модели данных (схема)

### ChatRequest
- `message: string`
- `history: ChatMessage[]`

### ChatMessage
- `role: "user" | "assistant" | "system"`
- `content: string`

### ChatResponse
- `summary: string`
- `table: TableRow[]`
- `json: AssistantJsonPayload`
- `report_path: string | null`

### AssistantJsonPayload
- `selected_devices: SelectedDevice[]`
- `assumptions: string[]`
- `compatibility_notes: CompatibilityNote[]`
- `estimated_budget: number | null`
- `sources: SourceRef[]`
