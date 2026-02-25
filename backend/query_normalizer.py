"""
Нормализация поискового запроса для RAG: синонимы протоколов/категорий/экосистем
и извлечение фильтров по метаданным каталога устройств.
"""
from __future__ import annotations

import re

# Синонимы и маппинг на значения в каталоге (protocol, category, ecosystem)
PROTOCOL_SYNONYMS: dict[str, str] = {
    "zigbee": "Zigbee",
    "зигби": "Zigbee",
    "zwave": "Z-Wave",
    "z-wave": "Z-Wave",
    "звейв": "Z-Wave",
    "matter": "Matter",
    "маттер": "Matter",
    "thread": "Thread",
    "wi-fi": "Wi-Fi",
    "wifi": "Wi-Fi",
}

CATEGORY_SYNONYMS: dict[str, str] = {
    # В каталоге devices.json категории обычно: Device/light/switch/sensor/thermostat/hub.
    "датчик движения": "sensor",
    "движение": "sensor",
    "motion sensor": "sensor",
    "датчик освещённости": "sensor",
    "датчик": "sensor",
    "сенсор": "sensor",
    "sensor": "sensor",
    "лампочка": "light",
    "свет": "light",
    "light bulb": "light",
    "light": "light",
    "выключатель": "switch",
    "розетка": "switch",
    "smart plug": "switch",
    "switch": "switch",
    "хаб": "hub",
    "hub": "hub",
    "термостат": "thermostat",
    "thermostat": "thermostat",
}

ECOSYSTEM_SYNONYMS: dict[str, str] = {
    "home assistant": "Home Assistant",
    "zigbee2mqtt": "Zigbee2MQTT",
    "z2m": "Zigbee2MQTT",
    "z-wave": "Z-Wave",
    "zwave": "Z-Wave",
    "philips hue": "Philips Hue",
    "hue": "Philips Hue",
    "ikea": "IKEA",
    "aqara": "Aqara",
}


ALLOWED_FILTER_KEYS = ("protocol", "category", "ecosystem")


def canonicalize_filter_value(key: str, value: str) -> str | None:
    """
    Приводит значение фильтра к каноническому значению каталога.
    Возвращает None, если значение не распознано.
    """
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip()
    lower = raw.lower()

    if key == "protocol":
        if lower in (k.lower() for k in PROTOCOL_SYNONYMS):
            for synonym, canonical in PROTOCOL_SYNONYMS.items():
                if synonym.lower() == lower:
                    return canonical
        if raw in ("Zigbee", "Z-Wave", "Matter", "Thread", "Wi-Fi"):
            return raw
        return None

    if key == "category":
        if lower in (k.lower() for k in CATEGORY_SYNONYMS):
            for synonym, canonical in CATEGORY_SYNONYMS.items():
                if synonym.lower() == lower:
                    return canonical
        if lower in ("device", "light", "switch", "sensor", "thermostat", "hub"):
            return "Device" if lower == "device" else lower
        return None

    if key == "ecosystem":
        if lower in (k.lower() for k in ECOSYSTEM_SYNONYMS):
            for synonym, canonical in ECOSYSTEM_SYNONYMS.items():
                if synonym.lower() == lower:
                    return canonical
        if raw in ("Zigbee2MQTT", "Z-Wave", "Home Assistant", "Philips Hue", "IKEA", "Aqara"):
            return raw
        return None

    return None


def normalize_filters(filters: dict | None) -> dict[str, str]:
    """
    Оставляет только поддерживаемые ключи и канонизирует значения.
    """
    if not filters:
        return {}
    normalized: dict[str, str] = {}
    for key in ALLOWED_FILTER_KEYS:
        value = filters.get(key) if isinstance(filters, dict) else None
        canonical = canonicalize_filter_value(key, value) if value is not None else None
        if canonical:
            normalized[key] = canonical
    return normalized


def extract_filters_from_query(query: str) -> dict[str, str]:
    """
    Извлекает фильтры (protocol, category, ecosystem) из текста запроса
    по словарю синонимов.
    """
    if not query or not query.strip():
        return {}
    lower = query.lower().strip()
    filters: dict[str, str] = {}
    for synonym, value in PROTOCOL_SYNONYMS.items():
        if synonym in lower:
            filters["protocol"] = value
            break
    for synonym, value in CATEGORY_SYNONYMS.items():
        if synonym in lower:
            filters["category"] = value
            break
    for synonym, value in ECOSYSTEM_SYNONYMS.items():
        if synonym in lower:
            filters["ecosystem"] = value
            break
    return normalize_filters(filters)


def normalize_query_for_search(query: str) -> str:
    """Нормализует запрос: подставляет канонические названия вместо синонимов."""
    if not query or not query.strip():
        return query
    text = query.strip()
    for synonym, value in PROTOCOL_SYNONYMS.items():
        text = re.sub(re.escape(synonym), value, text, flags=re.IGNORECASE)
    for synonym, value in list(CATEGORY_SYNONYMS.items())[:8]:
        text = re.sub(re.escape(synonym), value, text, flags=re.IGNORECASE)
    return text
