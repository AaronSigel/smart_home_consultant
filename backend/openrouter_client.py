from __future__ import annotations

import asyncio
import json
from typing import Sequence

import httpx

from config import get_settings
from schemas import ChatMessage


class OpenRouterClient:
    def __init__(self) -> None:
        self._settings = get_settings()
        self._base_url = "https://openrouter.ai/api/v1"
        self._max_retries = 3
        self._timeout = httpx.Timeout(connect=15.0, read=60.0, write=30.0, pool=10.0)

    async def chat(self, messages: Sequence[ChatMessage]) -> str:
        if not self._settings.openrouter_api_key:
            raise RuntimeError("OPENROUTER_API_KEY не задан в окружении")

        payload = {
            "model": self._settings.openrouter_model,
            "messages": [m.model_dump() for m in messages],
        }

        headers = {
            "Authorization": f"Bearer {self._settings.openrouter_api_key}",
            "HTTP-Referer": "http://localhost",
            "X-Title": "Smart Home Assistant",
        }
        last_err: Exception | None = None

        for attempt in range(1, self._max_retries + 1):
            try:
                async with httpx.AsyncClient(timeout=self._timeout) as client:
                    resp = await client.post(
                        f"{self._base_url}/chat/completions",
                        json=payload,
                        headers=headers,
                    )
                resp.raise_for_status()
                data = resp.json()
                return data["choices"][0]["message"]["content"]
            except httpx.HTTPStatusError as e:
                body = ""
                try:
                    err_json = e.response.json()
                    body = json.dumps(err_json, ensure_ascii=False)
                except Exception:
                    body = (e.response.text or "").strip()
                raise RuntimeError(
                    f"OpenRouter HTTP {e.response.status_code}: {body[:400]}"
                ) from e
            except (
                httpx.RemoteProtocolError,
                httpx.ReadTimeout,
                httpx.ConnectTimeout,
                httpx.ConnectError,
                httpx.ReadError,
                httpx.WriteError,
                httpx.PoolTimeout,
            ) as e:
                last_err = e
                if attempt >= self._max_retries:
                    break
                await asyncio.sleep(0.6 * attempt)
            except (KeyError, IndexError, TypeError, ValueError) as e:
                raise RuntimeError(f"Некорректный ответ OpenRouter: {e}") from e

        raise RuntimeError(
            f"OpenRouter временно недоступен после {self._max_retries} попыток: {last_err}"
        )


openrouter_client = OpenRouterClient()

