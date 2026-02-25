from __future__ import annotations

import logging
from pathlib import Path
from typing import Sequence

from openrouter_client import openrouter_client
from rag import rag_search, rag_search_cascade
from query_normalizer import extract_filters_from_query, normalize_filters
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

DEFAULT_PROFILE_HINTS = (
    "не принципиально", "не важно", "подбери сам", "подберите сами",
    "на твой выбор", "на ваш выбор", "любой протокол", "без разницы",
)

SELECTION_FAIL_MARKERS = (
    "не удалось подобрать устройства",
    "не найдено подходящих устройств",
    "не нашлось подходящих устройств",
)


def _user_wants_report(message: str) -> bool:
    """Проверяет, просит ли пользователь сформировать/сохранить отчёт."""
    lower = (message or "").strip().lower()
    return any(kw in lower for kw in REPORT_REQUEST_KEYWORDS)


def _user_allows_default_profile(message: str) -> bool:
    """Проверяет, разрешил ли пользователь подобрать «на усмотрение ассистента»."""
    lower = (message or "").strip().lower()
    return any(kw in lower for kw in DEFAULT_PROFILE_HINTS)


def _recent_selection_failures(history: Sequence[ChatMessage], max_messages: int = 8) -> int:
    """
    Подсчитывает последние ответы ассистента с неудачным подбором,
    чтобы не повторять один и тот же уточняющий шаблон по кругу.
    """
    if not history:
        return 0
    recent = history[-max_messages:]
    count = 0
    for msg in recent:
        if msg.role != "assistant" or not msg.content:
            continue
        lower = msg.content.lower()
        if any(marker in lower for marker in SELECTION_FAIL_MARKERS):
            count += 1
    return count


def _parse_planner_output(text: str) -> tuple[dict | None, bool, bool, str | None]:
    """
    Извлекает из ответа Planner JSON: filters, need_report, need_web_search, request_type.
    request_type — один из: onboarding, kit_selection, informational, comparison, compatibility; иначе None.
    Ищет JSON в строках ответа и в ```json ... ``` блоках.
    """
    import json
    import re
    filters: dict | None = None
    need_report = False
    need_web_search = False
    request_type: str | None = None
    valid_types = ("onboarding", "kit_selection", "informational", "comparison", "compatibility")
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
                    filters = normalize_filters(f) or None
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
        return "По вашему запросу не найдено подходящих фрагментов. Попробуйте переформулировать или уточнить вопрос."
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


REQUEST_TYPE_PATTERNS = {
    "onboarding": (
        "что ты умеешь", "что вы умеете", "чем ты можешь помочь", "чем вы можете помочь",
        "что ты можешь", "что вы можете", "что ты можешь делать", "что вы можете делать",
        "расскажи, что ты можешь", "расскажи что ты можешь", "расскажи, что вы можете",
        "с чего начать", "как начать", "помоги начать", "какие есть сценарии", "что умеет система",
        "привет", "здравствуйте", "добрый день",
    ),
    "comparison": ("сравни", "сравнение", "разница между", "отличия", "compare", "difference between"),
    "compatibility": ("совместим", "совместимы", "хаб", "какие датчики", "какие устройства", "подойдёт к", "работает с"),
    "informational": (
        "что такое", "расскажи про", "расскажи о", "как работает", "объясни", "что значит",
        "что за протокол", "что за технология", "опиши", "информация о", "справка о",
    ),
}


def _detect_request_type(message: str) -> str:
    """
    Определяет тип запроса для роутера: onboarding | kit_selection | compatibility | comparison | informational.
    """
    if not message or not message.strip():
        return "kit_selection"
    lower = message.strip().lower()
    # Отдельное правило для формулировок о возможностях ассистента.
    if (
        ("что" in lower or "чем" in lower)
        and ("ты" in lower or "вы" in lower)
        and ("можешь" in lower or "можете" in lower or "умеешь" in lower or "умеете" in lower)
    ):
        return "onboarding"
    for req_type, keywords in REQUEST_TYPE_PATTERNS.items():
        if any(kw in lower for kw in keywords):
            return req_type
    return "kit_selection"


def _history_or_empty(request: ChatRequest) -> list[ChatMessage]:
    # Используем полную историю, если она есть.
    return request.history if request.history else []


def _recent_user_messages(history: Sequence[ChatMessage], max_messages: int = 2) -> list[str]:
    """Возвращает последние сообщения пользователя (без ассистента)."""
    if not history:
        return []
    user_msgs = [m.content.strip() for m in history if m.role == "user" and m.content and m.content.strip()]
    return user_msgs[-max_messages:]


def _build_rag_query(request: ChatRequest) -> str:
    """
    Сбор запроса для RAG с учётом контекста.
    Если текущее сообщение короткое или выглядит как уточнение, дополняем его последним сообщением пользователя.
    """
    base = (request.message or "").strip()
    if not base:
        return ""
    recent = _recent_user_messages(request.history, max_messages=1)
    if not recent:
        return base
    lower = base.lower()
    short = len(base.split()) <= 4
    follow_up = lower.startswith(
        ("а", "и", "ещё", "еще", "по", "про", "насчет", "насчёт", "как", "какие", "какая", "какой")
    )
    if short or follow_up:
        return f"{recent[-1]}\n{base}"
    return base


def _select_contexts_for_request(contexts: Sequence[RetrievedContext], request_type: str) -> list[RetrievedContext]:
    """Фильтрует и упорядочивает контекст по типу запроса."""
    devices = [c for c in contexts if c.kind == "device"]
    kb = [c for c in contexts if c.kind == "kb"]
    if request_type in ("informational", "comparison"):
        if kb:
            return kb[:10]
        return contexts[:10]
    # compatibility / kit_selection
    combined: list[RetrievedContext] = []
    combined.extend(devices[:8])
    combined.extend(kb[:4])
    return combined[:10] if combined else list(contexts[:10])


def _consultant_system_prompt(request_type: str) -> str:
    base = (
        "Ты веб-консультант по умному дому и автоматизации. "
        "Отвечай по-русски, кратко и по делу. "
        "Ты не управляешь устройствами напрямую и не выполняешь автоматизацию сам; "
        "твоя роль — консультировать, предлагать архитектуру и шаги настройки. "
        "Используй факты ТОЛЬКО из предоставленных материалов ниже. "
        "Если данных недостаточно — честно укажи допущения и сначала дай полезную предварительную рекомендацию. "
        "После этого задай максимум один уточняющий вопрос, который сильнее всего влияет на выбор. "
        "Допускаются общие рекомендации без конкретных характеристик/цифр. "
        "Не упоминай внутренние инструменты или источники и не используй слова «контекст», «база знаний», «веб-справка». "
        "Не придумывай характеристики."
    )
    if request_type == "onboarding":
        return (
            "Ты веб-консультант по умному дому. "
            "Пользователь просит объяснить возможности системы или начать работу. "
            "Важно: не заявляй, что ты сам выполняешь автоматизацию или управляешь устройствами. "
            "Говори, что ты помогаешь проектировать сценарии и выбирать решения. "
            "Дай связный ответ из 3 коротких частей: "
            "1) в чём именно консультируешь на практике; "
            "2) 3-5 типовых сценариев, которые можно реализовать; "
            "3) один следующий шаг для пользователя. "
            "На первом ответе не задавай список уточнений и не отвечай вопросом без пользы."
        )
    if request_type == "kit_selection":
        return base + " Сфокусируйся на подборе комплекта и шагах для уточнения требований."
    if request_type == "compatibility":
        return base + " Сфокусируйся на совместимости с хабом/экосистемой и ограничениях."
    if request_type == "comparison":
        return base + " Сфокусируйся на кратком сравнении и практических выводах."
    return base + " Дай краткую справку и предложи, что уточнить."


async def _synthesize_consultant_summary(
    user_message: str,
    request_type: str,
    context_text: str,
    rows: Sequence[TableRow],
    web_snippet: str,
) -> str:
    """
    Генерирует консультативное резюме по контексту (RAG + веб-справка).
    При ошибке или пустом ответе возвращает пустую строку (вызывающий сделает fallback).
    """
    if not (context_text.strip() or rows or web_snippet):
        return ""
    devices_block = ""
    if rows:
        lines = []
        for row in rows[:6]:
            constraints = f" Ограничения: {row.constraints}." if row.constraints else ""
            lines.append(f"- {row.device} — {row.role}. {row.reason}.{constraints}")
        devices_block = "\n".join(lines)

    parts = []
    if context_text.strip():
        parts.append(f"Материалы:\n{context_text[:3500]}")
    if devices_block:
        parts.append(f"Подобранные устройства:\n{devices_block}")
    if web_snippet:
        parts.append(f"Дополнительные данные:\n{web_snippet[:500]}")
    parts.append(f"Запрос пользователя: {user_message}")

    system = ChatMessage(role="system", content=_consultant_system_prompt(request_type))
    messages: Sequence[ChatMessage] = [system, ChatMessage(role="user", content="\n\n".join(parts))]
    try:
        reply = await openrouter_client.chat(messages)
        if reply and reply.strip():
            return reply.strip()
    except Exception as e:
        logger.warning("AgentB: synthesize summary failed: %s", e)
    return ""

def _should_force_pipeline(message: str) -> bool:
    """
    Жёсткие триггеры пайплайна, чтобы не промахнуться мимо подбора/отчёта.
    """
    if not message:
        return False
    lower = message.strip().lower()
    if _user_wants_report(lower):
        return True
    triggers = (
        "подбери", "подобери", "собери комплект", "комплект", "набор",
        "подбор", "рекомендации", "совместим", "сравни", "сравнение",
    )
    return any(t in lower for t in triggers)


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
            "- onboarding: знакомство с возможностями ассистента/системы («что ты умеешь», «с чего начать», приветствие с просьбой рассказать возможности).\n"
            "- informational: вопрос-справка («расскажи про», «что такое», «как работает», «объясни», «протокол Zigbee» и т.п.) — пользователь хочет получить объяснение, а не подбор устройств.\n"
            "- kit_selection: явный подбор набора устройств/датчиков под задачу (комнаты, бюджет, список устройств).\n"
            "- comparison: сравнение технологий или вариантов («сравни», «разница между», «отличия»).\n"
            "- compatibility: совместимость устройств с хабом/экосистемой.\n"
            "Извлеки требования (протокол Zigbee/Z-Wave/Matter, категория, экосистема) только если пользователь их указал. "
            "Ответь кратким планом на русском. В самом конце ответа обязательно выведи одну строку — только валидный JSON без markdown и переносов внутри значения: "
            '{"request_type": "onboarding"|"informational"|"kit_selection"|"comparison"|"compatibility", "filters": {} или {"protocol":"Zigbee"} и т.д., "need_report": false, "need_web_search": false}. '
            "Для фраз вроде «расскажи про протокол и зигби», «что такое зигби» всегда ставь request_type: \"informational\". "
            "Для фраз вроде «что ты умеешь», «с чего начать» всегда ставь request_type: \"onboarding\". "
            "need_report=true только если пользователь просит сохранить/выгрузить/сформировать отчёт. need_web_search=true только при необходимости справки из интернета."
        ),
    )
    history = _history_or_empty(request)
    messages: Sequence[ChatMessage] = [system, *history, ChatMessage(role="user", content=request.message)]
    logger.info("AgentA: start planning")
    try:
        plan_text = await openrouter_client.chat(messages)
        filters, need_report, need_web_search, planner_request_type = _parse_planner_output(plan_text)
        # Тип запроса: из ответа LLM, при невалидном/пустом — по ключевым словам
        request_type = (
            planner_request_type
            if planner_request_type
            else _detect_request_type(request.message)
        )
    except Exception as e:
        logger.warning("AgentA: planner failed, fallback to keywords: %s", e)
        filters, need_report, need_web_search, planner_request_type = None, False, False, None
        request_type = _detect_request_type(request.message)
    rag_query = _build_rag_query(request)
    if not planner_request_type:
        request_type = _detect_request_type(rag_query or request.message)
    query_filters = extract_filters_from_query(rag_query)
    merged_filters = normalize_filters({**query_filters, **(filters or {})}) if (query_filters or filters) else None
    default_profile_applied = False
    if request_type in ("kit_selection", "compatibility") and not merged_filters and _user_allows_default_profile(request.message):
        # Дефолтный профиль для случая «подбери сам», дальше каскад поиска сможет ослабить фильтры.
        merged_filters = {"protocol": "Zigbee", "ecosystem": "Home Assistant"}
        default_profile_applied = True
        logger.info("AgentA: default profile applied for auto-selection")
    if merged_filters:
        logger.info("AgentA: merged RAG filters %s", merged_filters)
    try:
        if request_type in ("kit_selection", "compatibility"):
            contexts = rag_search_cascade(
                query=rag_query or request.message,
                filters=merged_filters,
                limit=10,
                prefer_devices=True,
            )
        else:
            contexts = rag_search(rag_query or request.message, filters=merged_filters, limit=10)
    except Exception as e:
        logger.warning("AgentA: rag_search failed: %s", e)
        contexts = []
    contexts = _select_contexts_for_request(contexts, request_type)
    logger.info("AgentA: got %d contexts from RAG", len(contexts))
    logger.info("AgentA: request_type=%s (from planner=%s)", request_type, "yes" if planner_request_type else "keywords")
    web_snippet = ""
    if not need_web_search and request_type in ("informational", "comparison"):
        has_kb = any(ctx.kind == "kb" for ctx in contexts)
        if not has_kb:
            need_web_search = True
    if need_web_search:
        web_snippet = web_search(rag_query or request.message)
        if web_snippet:
            logger.info("AgentA: web_search returned %d chars", len(web_snippet))
    return {
        "contexts": contexts,
        "message": request.message,
        "need_report": need_report,
        "request_type": request_type,
        "web_snippet": web_snippet,
        "default_profile_applied": default_profile_applied,
        "selection_failures": _recent_selection_failures(request.history),
    }


async def agent_analyst(plan_result: dict) -> ChatResponse:
    """
    Agent B — Analyst & Synthesizer.
    Формирует итоговое резюме, таблицу и JSON. По запросу пользователя вызывает write_report.
    """
    contexts = plan_result.get("contexts", [])
    user_message = plan_result.get("message", "")
    request_type = plan_result.get("request_type", "kit_selection")
    web_snippet = plan_result.get("web_snippet", "")
    default_profile_applied = bool(plan_result.get("default_profile_applied", False))
    selection_failures = int(plan_result.get("selection_failures", 0))

    rows: list[TableRow] = []
    selected: list[SelectedDevice] = []
    sources = []
    has_kb = any(ctx.kind == "kb" for ctx in contexts)

    for ctx in contexts[:5]:
        if ctx.kind == "device" and ctx.device:
            if request_type == "informational" and has_kb:
                continue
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

    assumptions: list[str] = []
    if default_profile_applied:
        assumptions.append("Подбор выполнен с дефолтным профилем: Zigbee + Home Assistant.")

    payload = AssistantJsonPayload(
        selected_devices=selected,
        assumptions=assumptions,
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
    context_text = _build_context_for_synthesis(contexts)
    summary = await _synthesize_consultant_summary(
        user_message=user_message,
        request_type=request_type,
        context_text=context_text,
        rows=rows,
        web_snippet=web_snippet,
    )
    if not summary:
        if request_type == "informational":
            if kb_texts:
                summary = _summary_from_kb_chunks(kb_texts, max_chars=700)
            else:
                summary = "По вашему запросу нет релевантной справочной информации."
        else:
            if rows:
                summary = (
                    "Сформирован предварительный комплект устройств по вашему запросу на основе предзагруженного корпуса. "
                    "Проверьте таблицу рекомендаций и JSON-структуру, при необходимости можно уточнить требования."
                )
            else:
                if request_type in ("kit_selection", "compatibility") and (selection_failures >= 1 or _user_allows_default_profile(user_message)):
                    summary = (
                        "В каталоге пока не нашлось готового набора под ваши условия. "
                        "Чтобы не зацикливаться на одинаковых уточнениях, предлагаю двухэтапный план: "
                        "1) стартовый минимум (датчик протечки, датчик открытия, умная розетка, датчик температуры/влажности), "
                        "2) расширение после проверки совместимости и бюджета. "
                        "Подтвердите один приоритет: минимальная цена или максимальная надёжность."
                    )
                else:
                    summary = (
                        "Не удалось подобрать устройства из корпуса по вашему запросу. "
                        "Назовите один главный приоритет (бюджет, протокол или надёжность), и я пересчитаю подбор."
                    )
            if request_type == "comparison":
                summary = "Сравнение технологий/вариантов по данным корпуса. См. таблицу и источники ниже."
            elif request_type == "compatibility":
                summary = "Варианты совместимых устройств по данным корпуса. Проверьте ограничения в таблице."
        if web_snippet:
            summary += " Дополнительно: " + web_snippet[:200] + ("..." if len(web_snippet) > 200 else "") + "."

    logger.info(
        "AgentB: prepared response with %d devices, budget=%s",
        len(selected),
        payload.estimated_budget,
    )

    return ChatResponse(summary=summary, table=rows, payload=payload, report_path=report_path)


async def _router_use_pipeline(request: ChatRequest) -> bool:
    """
    Роутер: один вызов LLM решает, нужен ли пайплайн агентов (подбор устройств, отчёт, сравнение, совместимость)
    или достаточно ответа LLM по контексту (приветствия, простые вопросы).
    Возвращает True для пайплайна, False для прямого ответа LLM.
    """
    system = ChatMessage(
        role="system",
        content=(
            "Ты роутер. По сообщению пользователя ответь ОДНИМ словом:\n"
            "- pipeline — если нужен подбор устройств/датчиков, формирование отчёта, сравнение технологий или проверка совместимости с хабом/экосистемой.\n"
            "- direct — если это приветствие, знакомство с возможностями системы, общий вопрос, уточнение формулировки или ответ можно дать без подбора устройств и отчёта.\n"
            "Ответь только: pipeline или direct."
        ),
    )
    if _should_force_pipeline(request.message):
        logger.info("Router: forced pipeline by keyword")
        return True
    user_msg = ChatMessage(role="user", content=request.message.strip() or "Привет")
    history = _history_or_empty(request)
    messages: Sequence[ChatMessage] = [system, *history, user_msg]
    try:
        reply = await openrouter_client.chat(messages)
        decision = (reply or "").strip().lower()
        if "pipeline" in decision:
            logger.info("Router: LLM chose pipeline")
            return True
    except Exception as e:
        logger.warning("Router: LLM call failed, using direct: %s", e)
    logger.info("Router: LLM chose direct")
    return False


async def handle_chat_direct_llm(request: ChatRequest) -> ChatResponse:
    """
    Режим без агентов: RAG (контекст) + один вызов LLM.
    Ответ возвращается в summary; table и json пустые.
    """
    rag_query = _build_rag_query(request)
    request_type = _detect_request_type(request.message)
    if request_type != "onboarding":
        request_type = _detect_request_type(rag_query or request.message)
    contexts: list[RetrievedContext] = []
    context_text = ""
    if request_type != "onboarding":
        merged_filters = extract_filters_from_query(rag_query) or None
        if merged_filters:
            merged_filters = normalize_filters(merged_filters) or None
        contexts = rag_search(rag_query or request.message, filters=merged_filters, limit=10)
        context_text = _build_context_for_synthesis(contexts)
    web_snippet = ""
    if not context_text.strip() and request_type in ("informational", "comparison"):
        web_snippet = web_search(rag_query or request.message)

    system = ChatMessage(role="system", content=_consultant_system_prompt(request_type))
    parts = []
    if context_text.strip():
        parts.append(f"Материалы:\n{context_text}")
    if web_snippet:
        parts.append(f"Дополнительные данные:\n{web_snippet[:500]}")
    parts.append(f"Запрос пользователя: {request.message}")
    user_content = "\n\n".join(parts)
    history = _history_or_empty(request)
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
        payload=AssistantJsonPayload(),
        report_path=None,
    )


async def handle_chat(request: ChatRequest) -> ChatResponse:
    """
    Оркестратор: по умолчанию пользователь взаимодействует с LLM; пайплайн агентов вызывается только при необходимости.
    - disable_agents=True: всегда только LLM (RAG + ответ), пайплайн отключён.
    - Иначе: роутер (LLM) решает — direct (ответ LLM) или pipeline (agent_planner -> agent_analyst).
    """
    if _detect_request_type(request.message) == "onboarding":
        logger.info("Router: forced direct LLM for onboarding")
        return await handle_chat_direct_llm(request)

    if get_settings().disable_agents:
        logger.info("Router: direct LLM only (agents disabled)")
        return await handle_chat_direct_llm(request)

    try:
        use_pipeline = await _router_use_pipeline(request)
    except Exception as e:
        logger.warning("Router: failed, fallback to direct: %s", e)
        use_pipeline = False
    if use_pipeline:
        logger.info("Router: running agent pipeline")
        try:
            plan_result = await agent_planner(request)
            response = await agent_analyst(plan_result)
            logger.info("Router: pipeline finished")
            return response
        except Exception as e:
            logger.warning("Router: pipeline failed, fallback to direct: %s", e)
            return await handle_chat_direct_llm(request)

    logger.info("Router: direct LLM response")
    return await handle_chat_direct_llm(request)
