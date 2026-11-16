"""ChatLLM over OpenRouter's OpenAI-compatible chat completions API."""

import json
from collections.abc import AsyncIterator, Sequence
from typing import Any, overload

import httpx2
from pydantic import BaseModel, ValidationError

from mockint.domain.llm import ChatMessage


class LLMError(RuntimeError):
    """The provider failed or kept returning output that does not fit the schema."""


class OpenRouterChatLLM:
    def __init__(
        self,
        client: httpx2.AsyncClient,
        *,
        fallback_models: Sequence[str] = (),
        schema_retries: int = 1,
    ) -> None:
        """``client`` has ``base_url`` (``https://openrouter.ai/api/v1``) and the auth header."""
        self._client = client
        self._fallbacks = list(fallback_models)
        self._schema_retries = schema_retries

    def _body(self, messages: Sequence[ChatMessage], model: str, **extra: Any) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": model,
            "messages": [m.model_dump() for m in messages],
            **extra,
        }
        if self._fallbacks:
            body["models"] = [model, *self._fallbacks]
        return body

    async def _post(self, body: dict[str, Any]) -> str:
        try:
            resp = await self._client.post("/chat/completions", json=body)
            resp.raise_for_status()
            content = resp.json()["choices"][0]["message"]["content"]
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
