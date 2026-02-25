"""Тесты парсинга вывода Planner и роутера по типу запроса."""
from agents import _parse_planner_output, _detect_request_type


def test_parse_planner_output_empty():
    f, nr, nw = _parse_planner_output("")
    assert f is None
    assert nr is False
    assert nw is False


def test_parse_planner_output_json():
    text = 'План: подбор. {"filters": {"protocol": "Zigbee"}, "need_report": true, "need_web_search": false}'
    f, nr, nw = _parse_planner_output(text)
    assert f == {"protocol": "Zigbee"}
    assert nr is True
    assert nw is False


def test_detect_request_type_comparison():
    assert _detect_request_type("Сравни Zigbee и Matter") == "comparison"


def test_detect_request_type_compatibility():
    assert _detect_request_type("какие датчики совместимы с хабом") == "compatibility"


def test_detect_request_type_kit():
    assert _detect_request_type("подбери комплект для квартиры") == "kit_selection"
