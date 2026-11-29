"""Minimal client for any OpenAI-compatible chat-completions API (Gemini, Groq, OpenRouter, Ollama...)."""
from __future__ import annotations

import asyncio
import json
import logging
import random
import re
import time
from typing import Any, Protocol

import httpx

log = logging.getLogger(__name__)


class LLMError(Exception):
    pass


class JSONModel(Protocol):
    model: str

    async def json_chat(self, system: str, user: str, *, max_tokens: int = 4096) -> dict[str, Any]: ...


class LLMClient:
    def __init__(self, base_url: str, api_key: str, model: str, rpm: int = 10, timeout: float = 180.0):
        self.model = model
        self._url = f"{base_url.rstrip('/')}/chat/completions"
        self._key = api_key
        self._gap = 60.0 / max(rpm, 1)
        self._http = httpx.AsyncClient(timeout=timeout)
        self._gate = asyncio.Lock()
        self._last = 0.0
        self._json_mode = True

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _throttle(self) -> None:
        async with self._gate:
            wait = self._gap - (time.monotonic() - self._last)
            if wait > 0:
                await asyncio.sleep(wait)
            self._last = time.monotonic()

    async def json_chat(self, system: str, user: str, *, max_tokens: int = 4096) -> dict[str, Any]:
        if not self._key:
            raise LLMError("LLM_API_KEY is not set")
        last_err = "unknown"
        for attempt in range(6):
            await self._throttle()
            body: dict[str, Any] = {
                "model": self.model,
                "temperature": 0.1,
                "max_tokens": max_tokens,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            }
            if self._json_mode:
                body["response_format"] = {"type": "json_object"}
            try:
                resp = await self._http.post(self._url, json=body, headers={"Authorization": f"Bearer {self._key}"})
            except httpx.TransportError as exc:
                last_err = f"{type(exc).__name__}: {exc}"
                await self._backoff(attempt, last_err)
                continue

            if resp.status_code == 400 and self._json_mode and "response_format" in resp.text:
                log.warning("provider rejected response_format; falling back to prompt-only JSON")
                self._json_mode = False
                continue
            if resp.status_code in (429, 500, 502, 503, 504):
                last_err = f"HTTP {resp.status_code}"
                await self._backoff(attempt, last_err, resp.headers.get("Retry-After"))
                continue
            if resp.status_code >= 400:
                raise LLMError(f"HTTP {resp.status_code}: {resp.text[:300]}")

            try:
                content = resp.json()["choices"][0]["message"]["content"]
                return parse_json(content)
            except (KeyError, IndexError, ValueError) as exc:
                last_err = f"bad response: {exc}"
                log.warning("LLM returned unusable output (%s); retrying", last_err)
        raise LLMError(f"LLM call failed after retries: {last_err}")

    @staticmethod
    async def _backoff(attempt: int, reason: str, retry_after: str | None = None) -> None:
        try:
            delay = min(float(retry_after), 90.0) if retry_after else None
        except ValueError:
            delay = None
        delay = delay if delay is not None else min(60.0, 4 * 2**attempt) + random.uniform(0, 1)
        log.warning("LLM %s - retrying in %.0fs", reason, delay)
        await asyncio.sleep(delay)


_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.I)


def parse_json(content: str) -> dict[str, Any]:
    """Models sometimes wrap JSON in fences or prose; pull out the outermost object."""
    text = _FENCE.sub("", content.strip())
    try:
        value = json.loads(text)
    except ValueError:
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end <= start:
            raise ValueError("no JSON object in response")
        value = json.loads(text[start : end + 1])
    if not isinstance(value, dict):
        raise ValueError("expected a JSON object")
    return value
