"""Minimal async client for Cerebras' OpenAI-compatible Chat Completions API.

Plain httpx instead of an SDK: one dependency fewer and full control over retries.
"""

import asyncio
import json
import logging
import re

import httpx

log = logging.getLogger(__name__)

PREFERRED_MODELS = ("gpt-oss-120b", "llama-3.3-70b", "qwen-3-235b-a22b-instruct-2507", "llama3.1-8b")


class LLMError(Exception):
    pass


def parse_json_reply(text: str) -> dict:
    """Models sometimes wrap JSON in ```fences``` or add a sentence around it."""
    text = (text or "").strip()
    fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    if fenced:
        text = fenced.group(1)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start != -1 and end > start:
            try:
                return json.loads(text[start:end + 1])
            except json.JSONDecodeError:
                pass
    raise LLMError("Модель повернула не JSON")


class CerebrasClient:
    def __init__(self, api_key: str, model: str, base_url: str, timeout: float, concurrency: int,
                 transport: httpx.AsyncBaseTransport | None = None):
        self.api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.client = httpx.AsyncClient(timeout=timeout, headers={"Authorization": f"Bearer {api_key}"},
                                        transport=transport)
        # Free-tier rate limits are low; a semaphore keeps us under them instead of collecting 429s.
        self.semaphore = asyncio.Semaphore(max(1, concurrency))
        self._resolved = False
        self._json_mode = True
        self._fatal: str | None = None  # e.g. a rejected key: no point retrying it for every lead

    async def close(self) -> None:
        await self.client.aclose()

    async def resolve_model(self) -> str:
        """Use the configured model if the account has it, otherwise the best available one."""
        if self._fatal:
            raise LLMError(self._fatal)
        if self._resolved:
            return self.model
        try:
            response = await self.client.get(f"{self.base_url}/models")
            response.raise_for_status()
            available = [m["id"] for m in response.json().get("data", [])]
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in (401, 403):
                self._fatal = "Cerebras відхилив ключ API (401/403)"
                raise LLMError(self._fatal) from exc
            log.warning("Could not list Cerebras models (%s); using %s", exc, self.model)
            available = []
        if available and self.model not in available:
            fallback = next((m for m in PREFERRED_MODELS if m in available), available[0])
            log.warning("Model %s not available, using %s", self.model, fallback)
            self.model = fallback
        self._resolved = True
        return self.model

    async def chat_json(self, system: str, user: str, max_tokens: int = 2500) -> dict:
        await self.resolve_model()
        body = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "temperature": 0.5,
            "max_completion_tokens": max_tokens,
        }
        async with self.semaphore:
            for attempt in range(4):
                if self._json_mode:
                    body["response_format"] = {"type": "json_object"}
                else:
                    body.pop("response_format", None)
                try:
                    response = await self.client.post(f"{self.base_url}/chat/completions", json=body)
                except httpx.HTTPError as exc:
                    if attempt == 3:
                        raise LLMError(f"Cerebras недоступний: {type(exc).__name__}") from exc
                    await asyncio.sleep(2 ** attempt)
                    continue
                if response.status_code == 200:
                    content = response.json()["choices"][0]["message"].get("content") or ""
                    return parse_json_reply(content)
                if response.status_code == 400 and self._json_mode and "response_format" in response.text:
                    self._json_mode = False  # model without JSON mode: rely on the prompt instead
                    continue
                if response.status_code in (429, 500, 502, 503, 504) and attempt < 3:
                    retry_after = float(response.headers.get("retry-after", 0) or 0)
                    await asyncio.sleep(max(retry_after, 2 ** (attempt + 1)))
                    continue
                raise LLMError(f"Cerebras HTTP {response.status_code}: {response.text[:200]}")
        raise LLMError("Cerebras: вичерпано спроби")
