import json
from typing import Any

import httpx2
import pytest
from pydantic import BaseModel

from mockint.adapters.openrouter_llm import LLMError, OpenRouterChatLLM
from mockint.domain.llm import ChatMessage
from mockint.ports import ChatLLM

_llm_type: type[ChatLLM] = OpenRouterChatLLM
MESSAGES = [ChatMessage(role="user", content="hi")]


class Answer(BaseModel):
    value: int


def _reply(content: str) -> httpx2.Response:
    return httpx2.Response(200, json={"choices": [{"message": {"content": content}}]})


def _llm(handler: Any, *, fallbacks: tuple[str, ...] = (), retries: int = 1) -> OpenRouterChatLLM:
    client = httpx2.AsyncClient(
        base_url="https://or.test/api/v1", transport=httpx2.MockTransport(handler)
    )
    return OpenRouterChatLLM(client, fallback_models=fallbacks, schema_retries=retries)


async def test_plain_text_and_fallback_models() -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(json.loads(request.content))
        return _reply("hello")

    llm = _llm(handler, fallbacks=("b/model",))
    assert await llm.complete(MESSAGES, model="a/model") == "hello"
    assert seen[0]["models"] == ["a/model", "b/model"]
    assert seen[0]["messages"] == [{"role": "user", "content": "hi"}]


async def test_structured_output_strips_code_fence() -> None:
    llm = _llm(lambda _: _reply('```json\n{"value": 3}\n```'))
    assert await llm.complete(MESSAGES, model="m", response_schema=Answer) == Answer(value=3)


async def test_invalid_output_is_retried_with_the_error() -> None:
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        bodies.append(json.loads(request.content))
        return _reply('{"value": "x"}' if len(bodies) == 1 else '{"value": 7}')

    llm = _llm(handler)
    assert (await llm.complete(MESSAGES, model="m", response_schema=Answer)).value == 7
    assert len(bodies) == 2
    assert "does not match the schema" in bodies[1]["messages"][-1]["content"]


async def test_gives_up_after_retries() -> None:
    llm = _llm(lambda _: _reply("not json"), retries=1)
    with pytest.raises(LLMError, match="does not match Answer"):
        await llm.complete(MESSAGES, model="m", response_schema=Answer)


async def test_http_error_becomes_llm_error() -> None:
    llm = _llm(lambda _: httpx2.Response(429, json={"error": "rate limited"}))
    with pytest.raises(LLMError):
        await llm.complete(MESSAGES, model="m")


async def test_stream_yields_deltas() -> None:
    sse = (
        'data: {"choices":[{"delta":{"content":"Hel"}}]}\n\n'
        ": keep-alive\n\n"
        'data: {"choices":[{"delta":{"content":"lo"}}]}\n\n'
        'data: {"choices":[{"delta":{}}]}\n\n'
        "data: [DONE]\n\n"
    )
    llm = _llm(lambda _: httpx2.Response(200, text=sse))
    assert [d async for d in llm.stream(MESSAGES, model="m")] == ["Hel", "lo"]
