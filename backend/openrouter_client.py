from __future__ import annotations

from typing import Sequence

import httpx

from config import get_settings
from schemas import ChatMessage


class OpenRouterClient:
    def __init__(self) -> None:
        self._settings = get_settings()
        self._base_url = "https://openrouter.ai/api/v1"

    async def chat(self, messages: Sequence[ChatMessage]) -> str:
        if not self._settings.openrouter_api_key:
            raise RuntimeError("OPENROUTER_API_KEY не задан в окружении")

        payload = {
            "model": self._settings.openrouter_model,
            "messages": [m.model_dump() for m in messages],
        }

        async with httpx.AsyncClient(timeout=60) as client:
            resp = await client.post(
                f"{self._base_url}/chat/completions",
                json=payload,
                headers={
                    "Authorization": f"Bearer {self._settings.openrouter_api_key}",
                    "HTTP-Referer": "http://localhost",
                    "X-Title": "Smart Home Assistant",
                },
            )
            resp.raise_for_status()
            data = resp.json()
        return data["choices"][0]["message"]["content"]


openrouter_client = OpenRouterClient()

