"""LiveKit Agent that lets the InterviewDirector steer the conversation (plan S4).

The director owns stages and prompts; this class only wires it into LiveKit hooks:
instructions are refreshed whenever the stage changes, per-turn notes (Russian speech)
are added to the turn context, and a timer ends the interview when time is up.
"""

import asyncio
import logging
import time
from collections.abc import AsyncIterable, AsyncIterator, Awaitable, Callable
from contextlib import aclosing
from typing import Any, Literal

from livekit import rtc
from livekit.agents import Agent, AgentSession, FlushSentinel, ModelSettings, StopResponse, llm

# Not public API, but it is exactly what Agent.update_instructions applies to its own context.
from livekit.agents.voice.generation import update_instructions as update_ctx_instructions

from mockint.agent.audio_buffer import buffer_audio_start
from mockint.agent.early_close import CONTINUE_NOTE, guard_early_close
from mockint.agent.farewell import Farewell
from mockint.agent.monologue import guard_follow_up
from mockint.agent.recorder import SessionRecorder
from mockint.application.director import InterviewDirector
from mockint.application.interviewer import CLOSING_PHRASE, is_farewell
from mockint.application.scenario import StageChange
from mockint.application.turn_recovery import DialogueTurn, continuation_note
from mockint.domain.session import InterviewStage

logger = logging.getLogger(__name__)

TICK_S = 0.2
HintState = Literal["pending", "ready", "empty", "unavailable"]
# Writes the candidate's sample answer: (earlier dialogue as (speaker, text), the reply) -> text.
SuggestHint = Callable[[list[tuple[str, str]], str], Awaitable[str | None]]
# Some chat templates reject a request without any user message, which
# is the case for the opening greeting and for replies driven only by instructions.
SYNTHETIC_USER_TURN = "(The candidate is listening.)"
# ChatMessage.extra key: the stage whose instructions the reply was generated with.
STAGE_KEY = "interview_stage"


def reply_stage(message: llm.ChatMessage) -> InterviewStage | None:
    value = message.extra.get(STAGE_KEY)
    return InterviewStage(value) if isinstance(value, str) else None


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
        finish_session: Callable[[], Awaitable[None]] | None = None,
        farewell_grace_s: float = 3,
        farewell_max_wait_s: float = 8,
        wrap_up_idle_s: float = 15,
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
        self._finish_session = finish_session
        self._farewell: Farewell | None = None
        self._follow_up_allowed = False
        self._farewell_options = (farewell_grace_s, farewell_max_wait_s, wrap_up_idle_s)

    @property
    def closing(self) -> bool:
        return self._farewell is not None and self._farewell.closing

    def allow_follow_up_once(self) -> None:
        """The next reply may ask twice (welcome back, repeat): skip the monologue guard."""
        self._follow_up_allowed = True

    def deny_follow_up(self) -> None:
        self._follow_up_allowed = False

    def reset_idle(self) -> None:
        if self._farewell is not None:
            self._farewell.reset_idle()

    def committed_reply(self, message: llm.ChatMessage) -> None:
        if (
            self._farewell is not None
            and self._director.stage is InterviewStage.WRAP_UP
            and message.text_content
            and (
                is_farewell(message.text_content) or message.extra.get("interview_farewell") is True
            )
        ):
            self._farewell.committed(interrupted=message.interrupted)

    async def llm_node(
        self, chat_ctx: llm.ChatContext, tools: list[llm.Tool], model_settings: ModelSettings
    ) -> AsyncIterator[llm.ChatChunk | str | FlushSentinel]:
        if self.closing:
            return
        # A reply commits after it is spoken, possibly in the next stage. The stage it was
        # written for decides whether it invited the candidate's questions.
        yield llm.ChatChunk(
            id="stage",
            delta=llm.ChoiceDelta(role="assistant", extra={STAGE_KEY: self._director.stage.value}),
        )
        spoken: list[str] = []
        async for chunk in self._reply_node(chat_ctx, tools, model_settings):
            if isinstance(chunk, str):
                spoken.append(chunk)
            elif isinstance(chunk, llm.ChatChunk) and chunk.delta and chunk.delta.content:
                spoken.append(chunk.delta.content)
            yield chunk
        if self._director.stage is InterviewStage.WRAP_UP and is_farewell("".join(spoken)):
            # The SDK carries delta.extra to this generation's committed ChatMessage,
            # including interrupted playback. Cancelled speculative replies never commit.
            yield llm.ChatChunk(
                id="farewell",
                delta=llm.ChoiceDelta(role="assistant", extra={"interview_farewell": True}),
            )

    async def _reply_node(
        self, chat_ctx: llm.ChatContext, tools: list[llm.Tool], model_settings: ModelSettings
    ) -> AsyncIterator[llm.ChatChunk | str | FlushSentinel]:
        context = with_user_turn(chat_ctx)
        guarded = (
            not self._follow_up_allowed
            and not self.closing
            and self._director.stage
            not in (InterviewStage.CANDIDATE_QUESTIONS, InterviewStage.WRAP_UP)
        )
        self._follow_up_allowed = False
        # Before the candidate's questions a goodbye is always premature.
        early = not self.closing and self._director.stage in (
            InterviewStage.SMALL_TALK,
            InterviewStage.EXPERIENCE,
            InterviewStage.TECHNICAL,
        )

        def respond(ctx: llm.ChatContext) -> AsyncIterator[llm.ChatChunk | str | FlushSentinel]:
            return guard_follow_up(
                Agent.default.llm_node(self, ctx, tools, model_settings), active=guarded
            )

        def go_on() -> AsyncIterator[llm.ChatChunk | str | FlushSentinel]:
            ctx = context.copy()
            ctx.add_message(role="system", content=CONTINUE_NOTE)
            return respond(ctx)

        def generate() -> AsyncIterator[llm.ChatChunk | str | FlushSentinel]:
            return guard_early_close(respond(context), active=early, recover=go_on)

        if (send := self._on_hint) is None or self._suggest_hint is None:
            async for chunk in generate():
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
            async for chunk in generate():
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
        if not self._director.started or self.closing:
            raise StopResponse()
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
        grace, max_wait, idle = self._farewell_options
        self._farewell = Farewell(
            clock=time.monotonic,
            finish=lambda: self._finish(session),
            say_goodbye=lambda: session.generate_reply(
                instructions=f"Close the interview now. End with: {CLOSING_PHRASE}"
            ),
            on_closing=self._recorder.on_closing,
            grace_s=grace,
            max_wait_s=max_wait,
            idle_s=idle,
        )
        session.on(
            "conversation_item_added",
            lambda ev: (
                self.committed_reply(ev.item)
                if isinstance(ev.item, llm.ChatMessage) and ev.item.role == "assistant"
                else None
            ),
        )
        self._timer = asyncio.create_task(self._run_timer(session), name="interview-timer")

    def stop_timer(self) -> None:
        if self._timer is not None:
            self._timer.cancel()

    async def _finish(self, session: AgentSession[Any]) -> None:
        if self._finish_session is not None:
            await self._finish_session()
            return
        try:
            await self._drain()
            await self._recorder.close("timer")
            if self._on_timer_end is not None:
                await self._on_timer_end()
        finally:
            session.shutdown()

    async def _run_timer(self, session: AgentSession[Any]) -> None:
        assert self._farewell is not None
        while True:
            await asyncio.sleep(TICK_S)
            if self._director.clock_frozen and not self.closing:
                continue  # the candidate is away: neither stages nor the farewell advance
            if not self.closing and (change := self._director.tick()) is not None:
                await self._apply(change)
            if await self._farewell.tick(
                session,
                wrap_up=self._director.stage is InterviewStage.WRAP_UP,
                over=self._director.is_over,
            ):
                return
