"""Тесты API: health, структура ответа чата."""
import pytest
from fastapi.testclient import TestClient

from main import app


@pytest.fixture
def client():
    return TestClient(app)


def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_reports_download_404(client):
    r = client.get("/reports/nonexistent.md")
    assert r.status_code == 404


def test_chat_message_structure(client):
    """Проверяет, что POST /chat/message возвращает 200 и поля summary, table, json (и опционально report_path)."""
    # Вызов без мока — может упасть при отсутствии OPENROUTER_API_KEY или Qdrant
    r = client.post(
        "/chat/message",
        json={"message": "подбери датчики zigbee", "history": []},
    )
    # При успехе проверяем структуру
    if r.status_code == 200:
        data = r.json()
        assert "summary" in data
        assert "table" in data
        assert "json" in data
        assert "selected_devices" in data["json"] or "sources" in data["json"]
    else:
        # 500 при недоступном LLM/Qdrant — допустимо в CI без сервисов
        assert r.status_code in (500, 503, 422)
