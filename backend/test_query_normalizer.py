"""Тесты нормализации запроса для RAG."""
from query_normalizer import extract_filters_from_query, normalize_query_for_search


def test_extract_filters_protocol_zigbee():
    q = "подбери устройства на зигби"
    f = extract_filters_from_query(q)
    assert f.get("protocol") == "Zigbee"


def test_extract_filters_protocol_zwave():
    f = extract_filters_from_query("датчики z-wave")
    assert f.get("protocol") == "Z-Wave"


def test_extract_filters_empty():
    assert extract_filters_from_query("") == {}
    assert extract_filters_from_query("   ") == {}


def test_normalize_query_adds_protocol():
    q = "лампочки зигби"
    out = normalize_query_for_search(q)
    assert "Zigbee" in out
