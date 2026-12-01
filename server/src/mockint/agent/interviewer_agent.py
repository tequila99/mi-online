"""LiveKit Agent that lets the InterviewDirector steer the conversation (plan S4).

The director owns stages and prompts; this class only wires it into LiveKit hooks:
instructions are refreshed whenever the stage changes, per-turn notes (Russian speech)
are added to the turn context, and a timer ends the interview when time is up.
"""

import asyncio
import logging
from collections.abc import AsyncIterable, AsyncIterator, Awaitable, Callable
from contextlib import aclosing
from typing import Any, Literal

from livekit import rtc
from livekit.agents import Agent, AgentSession, FlushSentinel, ModelSettings, llm

# Not public API, but it is exactly what Agent.update_instructions applies to its own context.
from livekit.agents.voice.generation import update_instructions as update_ctx_instructions

from mockint.agent.audio_buffer import buffer_audio_start
from mockint.agent.recorder import SessionRecorder
from mockint.application.director import InterviewDirector
from mockint.application.scenario import StageChange
from mockint.application.turn_recovery import DialogueTurn, continuation_note

logger = logging.getLogger(__name__)

TICK_S = 5.0
HintState = Literal["pending", "ready", "empty", "unavailable"]
# Writes the candidate's sample answer: (earlier dialogue as (speaker, text), the reply) -> text.
SuggestHint = Callable[[list[tuple[str, str]], str], Awaitable[str | None]]
# Some chat templates reject a request without any user message, which
# is the case for the opening greeting and for replies driven only by instructions.
SYNTHETIC_USER_TURN = "(The candidate is listening.)"


def with_user_turn(chat_ctx: llm.ChatContext) -> llm.ChatContext:
    """A copy of ``chat_ctx`` that has at least one user message.

    The synthetic message goes after the leading system prompt but before the trailing
    system messages, so instructions from ``generate_reply`` stay last. Only the LLM request
    sees it, not the session history.
    """
    context = chat_ctx.copy()
    if any(item.type == "message" and item.role == "user" for item in context.items):
        return context
    items = context.items
    leading = 0
    while leading < len(items) and _is_system(items[leading]):
        leading += 1
    at = len(items)
    while at > leading and _is_system(items[at - 1]):
        at -= 1
    items.insert(at, llm.ChatMessage(role="user", content=[SYNTHETIC_USER_TURN]))
    return context


def dialogue_turns(
    ctx: llm.ChatContext, new_message: llm.ChatMessage | None = None
) -> list[DialogueTurn]:
    messages = [
        item
        for item in ctx.items
        if isinstance(item, llm.ChatMessage)
        and item.role in ("assistant", "user")
        and (new_message is None or item.id != new_message.id)
    ]
    if new_message is not None:
        messages.append(new_message)
    return [
        DialogueTurn(item.role, item.text_content or "", item.interrupted)
        for item in messages
        if item.role in ("assistant", "user")
        and item.text_content
        and item.text_content != SYNTHETIC_USER_TURN
    ]


def _dialogue(chat_ctx: llm.ChatContext) -> list[tuple[str, str]]:
    """The spoken turns of the conversation so far, oldest first."""
    turns: list[tuple[str, str]] = []
    for item in chat_ctx.items:
        if item.type != "message" or item.role not in ("user", "assistant"):
            continue
        text = item.text_content
        if text and text != SYNTHETIC_USER_TURN:
            turns.append(("candidate" if item.role == "user" else "interviewer", text))
    return turns


def _is_system(item: llm.ChatItem) -> bool:
    return item.type == "message" and item.role in ("system", "developer")


class InterviewerAgent(Agent):
    def __init__(
        self,
        director: InterviewDirector,
        recorder: SessionRecorder,
        *,
        instructions: str,
        drain: Callable[[], Awaitable[None]],
        on_hint: Callable[[HintState, str | None], None] | None = None,
        suggest_hint: SuggestHint | None = None,
        on_timer_end: Callable[[], Awaitable[None]] | None = None,
        tts_start_buffer_s: float = 0.0,
        refine_transcript: Callable[[llm.ChatMessage], None] | None = None,
    ) -> None:
        super().__init__(instructions=instructions)
        self._director = director
        self._recorder = recorder
        self._drain = drain
        self._on_hint = on_hint
        self._suggest_hint = suggest_hint
        self._hint_task: asyncio.Task[None] | None = None
        self._on_timer_end = on_timer_end
        self._tts_start_buffer_s = tts_start_buffer_s
        self._refine_transcript = refine_transcript
        self._hint_generation = 0
        self._timer: asyncio.Task[None] | None = None

    async def llm_node(
        self, chat_ctx: llm.ChatContext, tools: list[llm.Tool], model_settings: ModelSettings
    ) -> AsyncIterator[llm.ChatChunk | str | FlushSentinel]:
        context = with_user_turn(chat_ctx)
        if (send := self._on_hint) is None or self._suggest_hint is None:
            async for chunk in Agent.default.llm_node(self, context, tools, model_settings):
                yield chunk
            return

        # The reply stream carries the spoken text only. The hint is a separate request that
        # starts when the reply is complete, so a malformed hint can never reach the voice.
        self._cancel_hint()
        self._hint_generation += 1
        generation = self._hint_generation
        send("pending", None)
        spoken: list[str] = []
        try:
            async for chunk in Agent.default.llm_node(self, context, tools, model_settings):
                if isinstance(chunk, str):
                    spoken.append(chunk)
                elif isinstance(chunk, llm.ChatChunk) and chunk.delta and chunk.delta.content:
                    spoken.append(chunk.delta.content)
                yield chunk
        except asyncio.CancelledError:
            if generation == self._hint_generation:
                send("empty", None)
            raise
        except Exception:
            if generation == self._hint_generation:
                send("unavailable", None)
            raise
        if generation != self._hint_generation:
            return
        reply = "".join(spoken).strip()
        if "?" not in reply:
            send("empty", None)  # nothing was asked, so there is nothing to answer
            return
        self._hint_task = asyncio.create_task(
            self._write_hint(generation, _dialogue(context), reply), name="live-interview-hint"
        )

    async def _write_hint(
        self, generation: int, dialogue: list[tuple[str, str]], reply: str
    ) -> None:
        assert self._on_hint is not None
        assert self._suggest_hint is not None
        try:
            answer = await self._suggest_hint(dialogue, reply)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning("could not write the hint", exc_info=True)
            if generation == self._hint_generation:
                self._on_hint("unavailable", None)
            return
        if generation == self._hint_generation:
            self._on_hint("ready" if answer else "empty", answer or None)

    def _cancel_hint(self) -> None:
        if self._hint_task is not None and not self._hint_task.done():
            self._hint_task.cancel()
        self._hint_task = None

    def close_hints(self) -> None:
        self._hint_generation += 1  # a hint that finishes now belongs to no reply
        self._cancel_hint()

    async def tts_node(
        self, text: AsyncIterable[str], model_settings: ModelSettings
    ) -> AsyncIterator[rtc.AudioFrame]:
        async with aclosing(Agent.default.tts_node(self, text, model_settings)) as audio:
            async for frame in buffer_audio_start(audio, duration_s=self._tts_start_buffer_s):
                yield frame

    async def _apply(self, change: StageChange) -> None:
        self._recorder.on_stage_changed(change)
        await self.update_instructions(await self._director.instructions())
        logger.info("stage -> %s", change.to_stage.value)

    async def on_user_turn_completed(
        self, turn_ctx: llm.ChatContext, new_message: llm.ChatMessage
    ) -> None:
        if self._refine_transcript is not None:
            self._refine_transcript(new_message)
        if (change := self._director.tick()) is not None:
            await self._apply(change)
            # turn_ctx is a copy taken before this hook: refresh its system prompt as well.
            update_ctx_instructions(turn_ctx, instructions=self.instructions, add_if_missing=True)
        # Refresh local suggestions after every answer; no remote planning request.
        await self.update_instructions(await self._director.instructions())
        update_ctx_instructions(turn_ctx, instructions=self.instructions, add_if_missing=True)
        note = self._director.user_turn_note(new_message.text_content or "")
        if note is None:
            continuation = continuation_note(
                dialogue_turns(turn_ctx, new_message), self._director.stage
            )
            new_message.extra["interview_continuation"] = (
                continuation.kind if continuation else None
            )
            note = continuation.text if continuation else None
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
