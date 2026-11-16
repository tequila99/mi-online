from collections.abc import AsyncIterator, Sequence
from typing import Protocol, overload, runtime_checkable

from pydantic import BaseModel

from mockint.domain.llm import ChatMessage


@runtime_checkable
class ChatLLM(Protocol):
    """Non-realtime LLM calls: evaluator passes, CV parsing."""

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
        """With ``response_schema`` returns a validated model, otherwise plain text."""
        ...

    def stream(self, messages: Sequence[ChatMessage], *, model: str) -> AsyncIterator[str]:
        """Text deltas. Declared with ``def`` so async-generator implementations match."""
        ...
