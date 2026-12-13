"""Cerebras client and LLM evaluation against a mocked HTTP transport."""

import asyncio
import json

import httpx

from app.ai.evaluator import Evaluator
from app.ai.llm import CerebrasClient
from app.models import Business, Lead

REPLY = {
    "score": 22, "summary": "Сайту немає.", "weaknesses": ["Немає сайту"],
    "offers": ["Лендінг або сайт під ключ"], "sms": "Привіт!", "email_subject": "Тема", "email_body": "Текст",
}


def make_transport(calls: list):
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "llama-3.3-70b"}, {"id": "llama3.1-8b"}]})
        body = json.loads(request.content)
        chat_calls = [c for c in calls if c.url.path.endswith("/chat/completions")]
        if len(chat_calls) == 1:
            return httpx.Response(429, headers={"retry-after": "0"}, json={"error": "rate limit"})
        assert body["model"] == "llama-3.3-70b"
        assert body["response_format"] == {"type": "json_object"}
        content = "```json\n" + json.dumps(REPLY, ensure_ascii=False) + "\n```"
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})
    return httpx.MockTransport(handler)


def test_llm_evaluation_with_model_fallback_and_retry(monkeypatch):
    async def no_sleep(_):
        return None
    monkeypatch.setattr(asyncio, "sleep", no_sleep)
    calls: list = []

    async def scenario():
        client = CerebrasClient("key", "gpt-oss-120b", "https://api.cerebras.ai/v1", 10, 1, transport=make_transport(calls))
        lead = Lead(id="1", business=Business(id="1", source="osm", name="Салон"), segment="no_site",
                    phone_type="mobile")
        evaluation = await Evaluator(client, "Тест").evaluate(lead)
        await client.close()
        return evaluation

    evaluation = asyncio.run(scenario())
    assert evaluation.generated_by == "llm" and evaluation.model == "llama-3.3-70b"
    assert evaluation.score == 22 and evaluation.priority == "hot"
    assert calls[0].headers["authorization"] == "Bearer key"


def test_llm_failure_falls_back_to_rules():
    def handler(request):
        if request.url.path.endswith("/models"):
            return httpx.Response(401, json={"error": "bad key"})
        raise AssertionError("chat should not be called")

    async def scenario():
        client = CerebrasClient("bad", "m", "https://api.cerebras.ai/v1", 10, 1, transport=httpx.MockTransport(handler))
        lead = Lead(id="1", business=Business(id="1", source="osm", name="Салон"), segment="no_site")
        evaluation = await Evaluator(client, "Тест").evaluate(lead)
        await client.close()
        return evaluation

    evaluation = asyncio.run(scenario())
    assert evaluation.generated_by == "rules"
    assert "401" in evaluation.note
    assert evaluation.priority == "cold"  # no phone, no email
