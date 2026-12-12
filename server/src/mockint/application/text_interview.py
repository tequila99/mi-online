"""Text-mode interview loop for debugging prompts without voice (plan S4).

Drives the same :class:`InterviewDirector` as the voice agent; only the transport differs.
"""

from collections.abc import AsyncIterator
from dataclasses import dataclass, field

from mockint.application.director import InterviewDirector, RequestKind
from mockint.application.scenario import StageChange
from mockint.domain.llm import ChatMessage
from mockint.ports import ChatLLM


@dataclass(slots=True)
class TextInterview:
    director: InterviewDirector
    llm: ChatLLM
    model: str
    history: list[ChatMessage] = field(default_factory=list)
    changes: list[StageChange] = field(default_factory=list)

    def begin(self) -> StageChange:
        change = self.director.start()
        self.changes.append(change)
        return change

    async def opening(self) -> AsyncIterator[str]:
        """The interviewer speaks first."""
        async for delta in self._reply(note=None):
            yield delta

    async def answer(self, text: str, language: str | None = None) -> AsyncIterator[str]:
        self.history.append(ChatMessage(role="user", content=text))
        note = self.director.user_turn_note(text, language)
        async for delta in self._reply(note=note):
            yield delta

    async def request(self, kind: RequestKind) -> AsyncIterator[str]:
        async for delta in self._reply(note=self.director.request_note(kind)):
            yield delta

    async def _reply(self, *, note: str | None) -> AsyncIterator[str]:
        if (change := self.director.tick()) is not None:
            self.changes.append(change)
        stage = self.director.stage
        system = await self.director.instructions()
        messages = [ChatMessage(role="system", content=system), *self.history]
        if note:
            messages.append(ChatMessage(role="system", content=note))
        parts: list[str] = []
        async for delta in self.llm.stream(messages, model=self.model):
            parts.append(delta)
            yield delta
        reply = "".join(parts)
        self.history.append(ChatMessage(role="assistant", content=reply))
        self.director.note_asked(reply, stage=stage)
