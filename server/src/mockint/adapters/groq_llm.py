"""ChatLLM over Groq's OpenAI-compatible chat completions API."""

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator, Sequence
from typing import Any, overload

import httpx2
from pydantic import BaseModel, ValidationError

from mockint.domain.llm import ChatMessage


class LLMError(RuntimeError):
    """The provider failed or kept returning output that does not fit the schema."""


logger = logging.getLogger(__name__)


class GroqChatLLM:
    def __init__(
        self,
        client: httpx2.AsyncClient,
        *,
        schema_retries: int = 1,
        reasoning_effort: str = "low",
        max_completion_tokens: int = 4096,
    ) -> None:
        """``client`` has ``base_url`` (``https://api.groq.com/openai/v1``) and the auth header.

        One instance per role: its own connection pool and its own reasoning effort.
        """
        self._client = client
        self._schema_retries = schema_retries
        self._reasoning_effort = reasoning_effort
        self._max_completion_tokens = max_completion_tokens

    async def aclose(self) -> None:
        await self._client.aclose()

    def _body(self, messages: Sequence[ChatMessage], model: str, **extra: Any) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": model,
            "messages": [m.model_dump() for m in messages],
            "reasoning_effort": self._reasoning_effort,
            "include_reasoning": False,
            "max_completion_tokens": self._max_completion_tokens,
            **extra,
        }
        return body

    async def _post(self, body: dict[str, Any]) -> str:
        try:
            started = time.perf_counter()
            for attempt in range(3):
                resp = await self._client.post("/chat/completions", json=body)
                if resp.status_code != 429 or attempt == 2:
                    break
                # Only batch work uses this adapter; the live voice SDK never queues here.
                delay = float(resp.headers.get("retry-after", "10"))
                if delay > 60:
                    break
                logger.warning("groq_batch_rate_limit retry_in_s=%.1f", delay)
                await asyncio.sleep(max(1, delay))
            resp.raise_for_status()
            usage = resp.json().get("usage", {})
            logger.info(
                "groq_llm model=%s input_tokens=%d output_tokens=%d "
                "latency_ms=%.0f estimated_usd=%.6f",
                body["model"],
                usage.get("prompt_tokens", 0),
                usage.get("completion_tokens", 0),
                (time.perf_counter() - started) * 1000,
                (usage.get("prompt_tokens", 0) * 0.15 + usage.get("completion_tokens", 0) * 0.60)
                / 1_000_000,
            )
            choice = resp.json()["choices"][0]
            content = choice["message"]["content"]
            if choice.get("finish_reason") == "length":
                # Reasoning plus the answer did not fit: a cut-off JSON would fail to parse anyway.
                raise LLMError("the completion was cut off at max_completion_tokens")
        except (httpx2.HTTPError, KeyError, IndexError, ValueError) as exc:
            raise LLMError(f"chat completion failed: {exc}") from exc
        if not isinstance(content, str):
            raise LLMError("the provider returned no text")
        return content

    @overload
    async def complete[T: BaseModel](
        self, messages: Sequence[ChatMessage], *, model: str, response_schema: type[T]
    ) -> T: ...

    @overload
    async def complete(
        self, messages: Sequence[ChatMessage], *, model: str, response_schema: None = None
    ) -> str: ...

    async def complete[T: BaseModel](
        self,
        messages: Sequence[ChatMessage],
        *,
        model: str,
        response_schema: type[T] | None = None,
    ) -> T | str:
        if response_schema is None:
            return await self._post(self._body(messages, model))

        response_format = {
            "type": "json_schema",
            "json_schema": {
                "name": response_schema.__name__,
                "strict": False,
                "schema": response_schema.model_json_schema(),
            },
        }
        convo = list(messages)
        last_error = ""
        for _ in range(self._schema_retries + 1):
            content = await self._post(
                self._body(convo, model, response_format=response_format, temperature=0)
            )
            try:
                return response_schema.model_validate_json(_strip_fence(content))
            except ValidationError as exc:
                last_error = str(exc)
                convo = [
                    *messages,
                    ChatMessage(role="assistant", content=content),
                    ChatMessage(
                        role="user",
                        content="The JSON does not match the schema, return a corrected JSON "
                        f"only. Errors:\n{last_error}",
                    ),
                ]
        raise LLMError(f"output does not match {response_schema.__name__}: {last_error}")

    async def stream(self, messages: Sequence[ChatMessage], *, model: str) -> AsyncIterator[str]:
        body = self._body(messages, model, stream=True)
        try:
            async with self._client.stream("POST", "/chat/completions", json=body) as resp:
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line.removeprefix("data:").strip()
                    if data == "[DONE]":
                        return
                    delta = json.loads(data)["choices"][0].get("delta", {}).get("content")
                    if delta:
                        yield delta
        except (httpx2.HTTPError, KeyError, IndexError, ValueError) as exc:
            raise LLMError(f"chat stream failed: {exc}") from exc


def _strip_fence(text: str) -> str:
    """Some models wrap JSON in a ```json fence despite response_format."""
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else ""
        text = text.removesuffix("```").strip()
    return text
