from __future__ import annotations

import logging
from pathlib import Path
from typing import Sequence

from openrouter_client import openrouter_client
from rag import rag_search
from query_normalizer import extract_filters_from_query
from config import get_settings
from schemas import (
    AssistantJsonPayload,
    ChatMessage,
    ChatRequest,
    ChatResponse,
    RetrievedContext,
    SelectedDevice,
    SourceRef,
    TableRow,
)
from tools import calc_budget, write_report, web_search


logger = logging.getLogger(__name__)

# Триггеры запроса отчёта пользователем
REPORT_REQUEST_KEYWORDS = (
    "сохрани отчёт", "выгрузи отчёт", "сохрани отчет", "выгрузи отчет",
    "сформируй отчёт", "сформируй отчет", "отчёт по подбору", "отчет по подбору",
)


def _user_wants_report(message: str) -> bool:
    """Проверяет, просит ли пользователь сформировать/сохранить отчёт."""
    lower = (message or "").strip().lower()
    return any(kw in lower for kw in REPORT_REQUEST_KEYWORDS)


def _parse_planner_output(text: str) -> tuple[dict | None, bool, bool, str | None]:
    """
    Извлекает из ответа Planner JSON: filters, need_report, need_web_search, request_type.
    request_type — один из: kit_selection, informational, comparison, compatibility; иначе None.
    Ищет JSON в строках ответа и в ```json ... ``` блоках.
    """
    import json
    import re
    filters: dict | None = None
    need_report = False
    need_web_search = False
    request_type: str | None = None
    valid_types = ("kit_selection", "informational", "comparison", "compatibility")
    if not text or not text.strip():
        return None, False, False, None

    def try_parse(s: str) -> bool:
        nonlocal filters, need_report, need_web_search, request_type
        s = s.strip().strip("`").strip()
        # Убираем markdown блок
        if s.startswith("json"):
            s = s[4:].strip()
        for raw in (s, re.sub(r"\s+", " ", s)):
            try:
                obj = json.loads(raw)
                if not isinstance(obj, dict):
                    return False
                f = obj.get("filters")
                if f and isinstance(f, dict):
                    filters = {k: v for k, v in f.items() if v is not None and k in ("protocol", "category", "ecosystem")}
                need_report = bool(obj.get("need_report", False))
                need_web_search = bool(obj.get("need_web_search", False))
                rt = obj.get("request_type")
                if isinstance(rt, str) and rt in valid_types:
                    request_type = rt
                return True
            except (json.JSONDecodeError, ValueError):
                continue
        return False

    # Сначала попытка из блока ```json ... ``` или ``` ... ```
    for block in re.findall(r"```(?:json)?\s*([\s\S]*?)```", text):
        if try_parse(block):
            return filters, need_report, need_web_search, request_type
    # По строкам: ищем строку, содержащую "request_type" или "filters"
    for line in text.strip().split("\n"):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "request_type" in line or ("filters" in line and "{" in line):
            start = line.index("{") if "{" in line else 0
            if try_parse(line[start:]):
                return filters, need_report, need_web_search, request_type
    return filters, need_report, need_web_search, request_type


def _summary_from_kb_chunks(kb_texts: list[str], max_chars: int = 700) -> str:
    """
    Собирает краткий ответ из текстов фрагментов БЗ без дублирования.
    Используется для информационных запросов («что такое Zigbee» и т.п.).
    """
    seen: set[str] = set()
    parts: list[str] = []
    total = 0
    for text in kb_texts:
        if not text or total >= max_chars:
            continue
        t = text.strip()
        # Пропускаем почти идентичные фрагменты
        key = t[:100] if len(t) > 100 else t
        if key in seen:
            continue
        seen.add(key)
        if len(t) + total <= max_chars:
            parts.append(t)
            total += len(t)
        else:
            parts.append(t[: max_chars - total].rstrip())
            total = max_chars
            break
    if not parts:
        return "По вашему запросу в базе знаний не найдено подходящих фрагментов. Попробуйте переформулировать или уточнить вопрос."
    return " ".join(parts).strip()


def _build_context_for_synthesis(contexts: Sequence) -> str:
    """Собирает единый текст контекста из RAG (kb + устройства) для передачи в LLM. Ограничение ~3500 символов."""
    parts: list[str] = []
    total = 0
    max_chars = 3500
    for ctx in contexts[:10]:
        if not isinstance(ctx, RetrievedContext):
            continue
        if ctx.kind == "kb" and ctx.kb_chunk and ctx.kb_chunk.text:
            t = ctx.kb_chunk.text.strip()
            if t and total < max_chars:
                take = t[: max_chars - total]
                parts.append(take)
                total += len(take)
        elif ctx.kind == "device" and ctx.device:
            d = ctx.device
            t = f"Устройство: {d.vendor} {d.model}, категория {d.category}, протокол {d.protocol}. {d.constraints and ', '.join(d.constraints[:2]) or ''}"
            if total + len(t) <= max_chars:
                parts.append(t)
                total += len(t)
        if total >= max_chars:
            break
    return "\n\n".join(parts) if parts else ""


async def _synthesize_informational_summary(user_message: str, context_text: str) -> str:
    """
    Генерирует краткий ответ на информационный вопрос по контексту из RAG через LLM.
    При ошибке или пустом ответе возвращает пустую строку (вызывающий сделает fallback).
    """
    if not context_text.strip():
        return ""
    system = ChatMessage(
        role="system",
        content=(
            "Ты помощник по умному дому и протоколам (Zigbee, Z-Wave, Matter). "
            "Ответь кратко и по делу на русском языке на вопрос пользователя, опираясь ТОЛЬКО на приведённый контекст. "
            "2–4 предложения. Не придумывай факты, которых нет в контексте. "
            "Если в контексте нет ответа на вопрос — напиши об этом одним предложением."
        ),
    )
    user_content = f"Контекст из базы:\n\n{context_text[:3500]}\n\nВопрос пользователя: {user_message}"
    messages: Sequence[ChatMessage] = [system, ChatMessage(role="user", content=user_content)]
    try:
        reply = await openrouter_client.chat(messages)
        if reply and reply.strip():
            return reply.strip()
    except Exception as e:
        logger.warning("AgentB: synthesize_informational_summary failed: %s", e)
    return ""


REQUEST_TYPE_PATTERNS = {
    "comparison": ("сравни", "сравнение", "разница между", "отличия", "compare", "difference between"),
    "compatibility": ("совместим", "совместимы", "хаб", "какие датчики", "какие устройства", "подойдёт к", "работает с"),
    "informational": (
        "что такое", "расскажи про", "расскажи о", "как работает", "объясни", "что значит",
        "что за протокол", "что за технология", "опиши", "информация о", "справка о",
    ),
}


def _detect_request_type(message: str) -> str:
    """
    Определяет тип запроса для роутера: kit_selection | compatibility | comparison | informational.
    """
    if not message or not message.strip():
        return "kit_selection"
    lower = message.strip().lower()
    for req_type, keywords in REQUEST_TYPE_PATTERNS.items():
        if any(kw in lower for kw in keywords):
            return req_type
    return "kit_selection"


async def agent_planner(request: ChatRequest) -> dict:
    """
    Agent A — Compatibility Planner.
    Извлекает требования, формирует план, возвращает структурированный план (фильтры, need_report) и вызывает RAG.
    """
    system = ChatMessage(
        role="system",
        content=(
            "Ты ассистент-планировщик по подбору устройств умного дома. "
            "Сначала определи тип запроса пользователя:\n"
            "- informational: вопрос-справка («расскажи про», «что такое», «как работает», «объясни», «протокол Zigbee» и т.п.) — пользователь хочет получить объяснение, а не подбор устройств.\n"
            "- kit_selection: явный подбор набора устройств/датчиков под задачу (комнаты, бюджет, список устройств).\n"
            "- comparison: сравнение технологий или вариантов («сравни», «разница между», «отличия»).\n"
            "- compatibility: совместимость устройств с хабом/экосистемой.\n"
            "Извлеки требования (протокол Zigbee/Z-Wave/Matter, категория, экосистема) только если пользователь их указал. "
            "Ответь кратким планом на русском. В самом конце ответа обязательно выведи одну строку — только валидный JSON без markdown и переносов внутри значения: "
            '{"request_type": "informational"|"kit_selection"|"comparison"|"compatibility", "filters": {} или {"protocol":"Zigbee"} и т.д., "need_report": false, "need_web_search": false}. '
            "Для фраз вроде «расскажи про протокол и зигби», «что такое зигби» всегда ставь request_type: \"informational\". "
            "need_report=true только если пользователь просит сохранить/выгрузить/сформировать отчёт. need_web_search=true только при необходимости справки из интернета."
        ),
    )
    history = request.history[-10:] if request.history else []
    messages: Sequence[ChatMessage] = [system, *history, ChatMessage(role="user", content=request.message)]
    logger.info("AgentA: start planning")
    plan_text = await openrouter_client.chat(messages)
    filters, need_report, need_web_search, planner_request_type = _parse_planner_output(plan_text)
    # Тип запроса: из ответа LLM, при невалидном/пустом — по ключевым словам
    request_type = (
        planner_request_type
        if planner_request_type
        else _detect_request_type(request.message)
    )
    query_filters = extract_filters_from_query(request.message)
    merged_filters = {**query_filters, **(filters or {})} if (query_filters or filters) else None
    if merged_filters:
        logger.info("AgentA: merged RAG filters %s", merged_filters)
    contexts = rag_search(request.message, filters=merged_filters, limit=10)
    logger.info("AgentA: got %d contexts from RAG", len(contexts))
    logger.info("AgentA: request_type=%s (from planner=%s)", request_type, "yes" if planner_request_type else "keywords")
    web_snippet = ""
    if need_web_search:
        web_snippet = web_search(request.message)
        if web_snippet:
            logger.info("AgentA: web_search returned %d chars", len(web_snippet))
    return {"contexts": contexts, "message": request.message, "need_report": need_report, "request_type": request_type, "web_snippet": web_snippet}


async def agent_analyst(plan_result: dict) -> ChatResponse:
    """
    Agent B — Analyst & Synthesizer.
    Формирует итоговое резюме, таблицу и JSON. По запросу пользователя вызывает write_report.
    """
    contexts = plan_result.get("contexts", [])
    user_message = plan_result.get("message", "")
    request_type = plan_result.get("request_type", "kit_selection")
    web_snippet = plan_result.get("web_snippet", "")

    rows: list[TableRow] = []
    selected: list[SelectedDevice] = []
    sources = []

    for ctx in contexts[:5]:
        if ctx.kind == "device" and ctx.device:
            rows.append(
                TableRow(
                    device=f"{ctx.device.vendor} {ctx.device.model}",
                    role=ctx.device.category,
                    reason="Подходит по протоколу/экосистеме (по данным корпуса).",
                    constraints=", ".join(ctx.device.constraints) if ctx.device.constraints else None,
                )
            )
            selected.append(
                SelectedDevice(
                    device_id=ctx.device.device_id,
                    qty=1,
                    role=ctx.device.category,
                )
            )
            for ref in ctx.device.source_refs:
                sources.append({"doc_id": ref, "chunk_id": None})
        elif ctx.kind == "kb" and ctx.kb_chunk:
            sources.append({"doc_id": ctx.kb_chunk.doc_id, "chunk_id": ctx.kb_chunk.chunk_id})

    payload = AssistantJsonPayload(
        selected_devices=selected,
        assumptions=[],
        compatibility_notes=[],
        estimated_budget=calc_budget(selected) if selected else None,
        sources=[SourceRef(**s) for s in sources] if sources else [],
    )

    report_path: str | None = None
    want_report = _user_wants_report(user_message) or plan_result.get("need_report", False)
    if want_report and (selected or rows):
        try:
            full_path = write_report("md", payload)
            # Для фронта возвращаем относительный URL для скачивания
            report_path = "/reports/" + Path(full_path).name
            logger.info("AgentB: wrote report to %s", full_path)
        except Exception as e:
            logger.warning("AgentB: write_report failed: %s", e)

    # Формируем summary в зависимости от типа запроса и наличия контента
    kb_texts = [ctx.kb_chunk.text for ctx in contexts[:5] if ctx.kind == "kb" and ctx.kb_chunk and ctx.kb_chunk.text]
    if request_type == "informational":
        context_text = _build_context_for_synthesis(contexts)
        summary = await _synthesize_informational_summary(user_message, context_text)
        if not summary and kb_texts:
            summary = _summary_from_kb_chunks(kb_texts, max_chars=700)
        if not summary:
            summary = (
                "По вашему запросу в базе найдена информация об устройствах и документации. "
                "См. таблицу и источники ниже."
            )
    else:
        summary = (
            "Сформирован предварительный комплект устройств по вашему запросу на основе предзагруженного корпуса. "
            "Проверьте таблицу рекомендаций и JSON-структуру, при необходимости можно уточнить требования."
        )
        if request_type == "comparison":
            summary = "Сравнение технологий/вариантов по данным корпуса. См. таблицу и источники ниже."
        elif request_type == "compatibility":
            summary = "Варианты совместимых устройств по данным корпуса. Проверьте ограничения в таблице."
    if web_snippet:
        summary += " Дополнительно из веб-справки: " + web_snippet[:200] + ("..." if len(web_snippet) > 200 else "") + "."

    logger.info(
        "AgentB: prepared response with %d devices, budget=%s",
        len(selected),
        payload.estimated_budget,
    )

    return ChatResponse(summary=summary, table=rows, json=payload, report_path=report_path)


async def handle_chat_direct_llm(request: ChatRequest) -> ChatResponse:
    """
    Режим без агентов: RAG (контекст) + один вызов LLM.
    Ответ возвращается в summary; table и json пустые.
    """
    merged_filters = extract_filters_from_query(request.message) or None
    if merged_filters:
        merged_filters = {k: v for k, v in merged_filters.items() if k in ("protocol", "category", "ecosystem")} or None
    contexts = rag_search(request.message, filters=merged_filters, limit=10)
    context_text = _build_context_for_synthesis(contexts)

    system = ChatMessage(
        role="system",
        content=(
            "Ты помощник по умному дому и протоколам (Zigbee, Z-Wave, Matter). "
            "Ответь на вопрос пользователя на русском языке, опираясь на приведённый контекст. "
            "Если в контексте нет ответа — скажи об этом кратко. Не придумывай факты."
        ),
    )
    user_content = f"Контекст из базы:\n\n{context_text}\n\nВопрос пользователя: {request.message}" if context_text.strip() else request.message
    history = request.history[-10:] if request.history else []
    messages: Sequence[ChatMessage] = [system, *history, ChatMessage(role="user", content=user_content)]

    try:
        reply = await openrouter_client.chat(messages)
        summary = (reply or "").strip() or "Не удалось сформировать ответ."
    except Exception as e:
        logger.warning("Direct LLM: chat failed: %s", e)
        summary = "Не удалось сформировать ответ из-за ошибки сервиса."

    return ChatResponse(
        summary=summary,
        table=[],
        json=AssistantJsonPayload(),
        report_path=None,
    )


async def handle_chat(request: ChatRequest) -> ChatResponse:
    """
    Высокоуровневая функция-оркестратор:
    Router -> Agent A (planner) -> RAG/tools -> Agent B (analyst).
    При disable_agents=True — только RAG + один вызов LLM (handle_chat_direct_llm).
    """
    if get_settings().disable_agents:
        logger.info("Router: direct LLM mode (agents disabled)")
        return await handle_chat_direct_llm(request)

    logger.info("Router: handling chat message")
    plan_result = await agent_planner(request)
    response = await agent_analyst(plan_result)
    logger.info("Router: finished processing message")
    return response

