# Архитектура и поток обработки

## Компоненты

1. Web UI (`web/`)
- Одностраничный чат.
- Отправка текстовых запросов на `/chat/message`.
- Голосовой ввод через `MediaRecorder` и `/chat/voice`.
- Локальный браузерный TTS через `speechSynthesis`.

2. Backend API (`backend/main.py`)
- FastAPI-приложение.
- CORS включен для всех origin.
- Основные endpoint'ы: `/health`, `/chat/message`, `/chat/voice`, `/ingest/reindex`, `/reports/{filename}`.

3. Оркестрация агентов (`backend/agents.py`)
- Router решает: direct LLM или pipeline.
- Pipeline: `agent_planner` -> `agent_analyst`.
- Fallback в direct режим при ошибках pipeline.

4. RAG-слой (`backend/rag.py`, `backend/query_normalizer.py`)
- Нормализация пользовательского запроса.
- Извлечение фильтров: `protocol`, `category`, `ecosystem`.
- Поиск в Qdrant по двум коллекциям: устройства + KB.

5. Данные/индексация (`backend/ingestion.py`)
- Индексация `data/devices.json` в `device_cards`.
- Индексация `data/kb/**` в `kb_chunks`.
- Чанкинг текста с перекрытием.

6. Внешние зависимости
- OpenRouter для LLM.
- Qdrant для векторного поиска.
- Локальные модели для эмбеддингов и STT.

## Логика маршрутизации запроса

1. Backend получает `ChatRequest`.
2. Если `DISABLE_AGENTS=true` -> direct LLM (`handle_chat_direct_llm`).
3. Иначе роутер (`_router_use_pipeline`) выбирает:
- `pipeline` для подбора/сравнения/совместимости/отчётов;
- `direct` для простых диалоговых запросов.
4. При `pipeline`:
- Planner формирует тип запроса, фильтры и необходимость web_search/report.
- Выполняется `rag_search`.
- Analyst формирует `summary`, `table`, `json`, опционально `report_path`.
5. При сбоях pipeline -> fallback в direct LLM.

## Формат ответа backend

Ответ `/chat/message` возвращает:
- `summary: string`
- `table: TableRow[]`
- `json: AssistantJsonPayload`
- `report_path: string | null`

## Диаграмма потока

```text
Web UI -> FastAPI /chat/message -> Router
  -> direct LLM path:
     RAG -> LLM -> ChatResponse
  -> pipeline path:
     Planner -> RAG (+ optional web_search)
     -> Analyst (+ optional write_report)
     -> ChatResponse
```

## Наблюдаемость

Backend логирует:
- вход/выход запросов (trace_id)
- решения роутера
- этапы Planner/Analyst
- ошибки fallback
