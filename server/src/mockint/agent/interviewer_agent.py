"""LiveKit Agent that lets the InterviewDirector steer the conversation (plan S4).

The director owns stages and prompts; this class only wires it into LiveKit hooks:
instructions are refreshed whenever the stage changes, per-turn notes (Russian speech)
are added to the turn context, and a timer ends the interview when time is up.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from livekit.agents import Agent, AgentSession, llm

# Not public API, but it is exactly what Agent.update_instructions applies to its own context.
from livekit.agents.voice.generation import update_instructions as update_ctx_instructions

from mockint.agent.recorder import SessionRecorder
from mockint.application.director import InterviewDirector
from mockint.application.scenario import StageChange

logger = logging.getLogger(__name__)

TICK_S = 5.0
FAREWELL_TIMEOUT_S = 30.0


class InterviewerAgent(Agent):
    def __init__(
        self,
        director: InterviewDirector,
        recorder: SessionRecorder,
        *,
        instructions: str,
        drain: Callable[[], Awaitable[None]],
    ) -> None:
        super().__init__(instructions=instructions)
        self._director = director
        self._recorder = recorder
        self._drain = drain
        self._timer: asyncio.Task[None] | None = None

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
            await asyncio.sleep(TICK_S)
            if (change := self._director.tick()) is not None:
                await self._apply(change)
        await self._farewell(session)

    async def _farewell(self, session: AgentSession[Any]) -> None:
        """Time is up: let the interviewer say goodbye, then close the session."""
        try:
            handle = session.generate_reply(
                instructions="Time is up. Thank the candidate, say goodbye and end the interview.",
                allow_interruptions=False,
            )
            await asyncio.wait_for(handle.wait_for_playout(), FAREWELL_TIMEOUT_S)
        except Exception:
            logger.exception("farewell failed")
        await self._drain()
        await self._recorder.close("timer")
        session.shutdown()
