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
    "датчик движения": "Motion sensor",
    "движение": "Motion sensor",
    "motion sensor": "Motion sensor",
    "датчик освещённости": "Light sensor",
    "лампочка": "Light bulb",
    "свет": "Light bulb",
    "light bulb": "Light bulb",
    "розетка": "Smart plug",
    "smart plug": "Smart plug",
    "хаб": "Hub",
    "hub": "Hub",
    "термостат": "Thermostat",
    "сенсор": "Sensor",
    "sensor": "Sensor",
}

ECOSYSTEM_SYNONYMS: dict[str, str] = {
    "home assistant": "Home Assistant",
    "zigbee2mqtt": "Zigbee2MQTT",
    "z2m": "Zigbee2MQTT",
    "philips hue": "Philips Hue",
    "hue": "Philips Hue",
    "ikea": "IKEA",
    "aqara": "Aqara",
}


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
    return filters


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
