"""LiveKit Agent that lets the InterviewDirector steer the conversation (plan S4).

The director owns stages and prompts; this class only wires it into LiveKit hooks:
instructions are refreshed whenever the stage changes, per-turn notes (Russian speech)
are added to the turn context, and a timer ends the interview when time is up.
"""

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any, Literal

from livekit.agents import Agent, AgentSession, FlushSentinel, ModelSettings, llm

# Not public API, but it is exactly what Agent.update_instructions applies to its own context.
from livekit.agents.voice.generation import update_instructions as update_ctx_instructions

from mockint.agent.recorder import SessionRecorder
from mockint.agent.reply_stream import HINT_INSTRUCTIONS, ReplyStream
from mockint.application.director import InterviewDirector
from mockint.application.scenario import StageChange

logger = logging.getLogger(__name__)

TICK_S = 5.0
HintState = Literal["pending", "ready", "empty", "unavailable"]


class InterviewerAgent(Agent):
    def __init__(
        self,
        director: InterviewDirector,
        recorder: SessionRecorder,
        *,
        instructions: str,
        drain: Callable[[], Awaitable[None]],
        on_hint: Callable[[HintState, str | None], None] | None = None,
        on_timer_end: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        super().__init__(instructions=instructions)
        self._director = director
        self._recorder = recorder
        self._drain = drain
        self._on_hint = on_hint
        self._on_timer_end = on_timer_end
        self._hint_generation = 0
        self._timer: asyncio.Task[None] | None = None

    async def llm_node(
        self, chat_ctx: llm.ChatContext, tools: list[llm.Tool], model_settings: ModelSettings
    ) -> AsyncIterator[llm.ChatChunk | str | FlushSentinel]:
        if (send := self._on_hint) is None:
            async for chunk in Agent.default.llm_node(self, chat_ctx, tools, model_settings):
                yield chunk
            return

        context = chat_ctx.copy()
        update_ctx_instructions(
            context, instructions=f"{self.instructions}\n\n{HINT_INSTRUCTIONS}", add_if_missing=True
        )
        reply = ReplyStream()
        self._hint_generation += 1
        generation = self._hint_generation
        send("pending", None)
        try:
            async for chunk in Agent.default.llm_node(self, context, tools, model_settings):
                if isinstance(chunk, str):
                    spoken = reply.push(chunk)
                    if spoken:
                        yield spoken
                elif isinstance(chunk, llm.ChatChunk) and chunk.delta and chunk.delta.content:
                    spoken = reply.push(chunk.delta.content)
                    if spoken or chunk.delta.tool_calls or chunk.usage:
                        yield chunk.model_copy(
                            update={
                                "delta": chunk.delta.model_copy(update={"content": spoken or None})
                            }
                        )
                else:
                    yield chunk
        except asyncio.CancelledError:
            if generation == self._hint_generation:
                send("empty", None)
            raise
        except Exception:
            if generation == self._hint_generation:
                send("unavailable", None)
            raise
        if generation == self._hint_generation:
            answer = reply.answer()
            if not reply.separated:
                send("unavailable", None)
            else:
                send("ready" if answer else "empty", answer or None)

    async def _apply(self, change: StageChange) -> None:
        self._recorder.on_stage_changed(change)
        await self.update_instructions(await self._director.instructions())
        logger.info("stage -> %s", change.to_stage.value)

    async def on_user_turn_completed(
        self, turn_ctx: llm.ChatContext, new_message: llm.ChatMessage
    ) -> None:
        if (change := self._director.tick()) is not None:
            await self._apply(change)
            # turn_ctx is a copy taken before this hook: refresh its system prompt as well.
            update_ctx_instructions(turn_ctx, instructions=self.instructions, add_if_missing=True)
        note = self._director.user_turn_note(new_message.text_content or "")
        if note:
            turn_ctx.add_message(role="system", content=note)

    def start_timer(self, session: AgentSession[Any]) -> None:
        """Advance stages while the candidate is silent, and end the interview on time."""
        self._timer = asyncio.create_task(self._run_timer(session), name="interview-timer")

    def stop_timer(self) -> None:
        if self._timer is not None:
            self._timer.cancel()

    async def _run_timer(self, session: AgentSession[Any]) -> None:
        while not self._director.is_over:
            await asyncio.sleep(min(TICK_S, self._director.remaining_s))
            if (change := self._director.tick()) is not None:
                await self._apply(change)
        try:
            await self._drain()
            await self._recorder.close("timer")
            if self._on_timer_end is not None:
                await self._on_timer_end()
        finally:
            session.shutdown()
