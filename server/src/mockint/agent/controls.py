"""Commands the candidate's client sends to the agent over LiveKit RPC (plan S5).

Free of LiveKit imports: the worker adapts these to ``register_rpc_method``. Only the
candidate may call them; anyone else in the room is refused.
"""

import logging
from collections.abc import Awaitable, Callable, Sequence
from time import monotonic
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from mockint.agent.recorder import SessionRecorder
from mockint.application.director import InterviewDirector, RequestKind
from mockint.application.turn_recovery import DialogueTurn
from mockint.domain.events import PlaybackStatsPayload

logger = logging.getLogger(__name__)


class ControlError(Exception):
    """A command the agent refuses; the message goes back to the caller."""


class _RequestPayload(BaseModel):
    kind: Literal["repeat"]


# Generous per-window bounds, including backgrounded WebViews. Never persist free text.
_Counter = Annotated[int, Field(ge=0, le=1_000_000_000)]
_Delay = Annotated[float, Field(ge=0, le=600_000, allow_inf_nan=False)]


class _StatsPayload(PlaybackStatsPayload):
    model_config = ConfigDict(strict=True, extra="forbid")
    packets_received: _Counter | None = None
    packets_lost: _Counter | None = None
    samples_received: _Counter | None = None
    concealed_samples: _Counter | None = None
    concealment_events: _Counter | None = None
    inserted_samples: _Counter | None = None
    removed_samples: _Counter | None = None
    jitter_ms: _Delay | None = None
    jitter_buffer_ms: _Delay | None = None
    rtt_ms: _Delay | None = None


class SessionControls:
    def __init__(
        self,
        *,
        candidate_identity: str,
        director: InterviewDirector,
        recorder: SessionRecorder,
        reply: Callable[[str], object],
        end: Callable[[], Awaitable[None]],
        can_reply: Callable[[], bool] = lambda: True,
        dialogue: Callable[[], Sequence[DialogueTurn]] | None = None,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        self._candidate = candidate_identity
        self._director = director
        self._recorder = recorder
        self._reply = reply
        self._end = end
        self._dialogue = dialogue
        self._can_reply = can_reply
        self._clock = clock
        self._last_stats = float("-inf")
        self._stats_count = 0

    def _check_caller(self, caller_identity: str) -> None:
        if caller_identity != self._candidate:
            raise ControlError("only the candidate may control the interview")

    async def request(self, caller_identity: str, payload: str) -> str:
        """Repeat: the interviewer says its last question again."""
        self._check_caller(caller_identity)
        try:
            kind: RequestKind = _RequestPayload.model_validate_json(payload).kind
        except ValidationError as exc:
            raise ControlError("unknown request") from exc
        if not self._can_reply():
            # Before the greeting or while closing: let the client say nobody is listening.
            raise ControlError("the interviewer cannot reply now")
        self._recorder.on_user_request(kind)
        dialogue = self._dialogue() if self._dialogue is not None else ()
        self._reply(self._director.request_note(kind, dialogue=dialogue))
        return "ok"

    async def stats(self, caller_identity: str, payload: str) -> str:
        """Best-effort diagnostics: invalid or excessive samples are silently discarded."""
        self._check_caller(caller_identity)
        now = self._clock()
        # The client sends every 5 s; leave slack for RPC jitter so a window is not dropped.
        if self._stats_count >= 200 or now - self._last_stats < 4 or len(payload) > 2048:
            return "ok"
        try:
            stats = _StatsPayload.model_validate_json(payload)
        except ValidationError:
            return "ok"
        if not stats.model_dump(exclude_none=True):
            return "ok"
        self._last_stats = now
        self._stats_count += 1
        self._recorder.on_playback_stats(stats)
        return "ok"

    async def end(self, caller_identity: str) -> str:
        """The candidate ends the interview on purpose: no reconnect window."""
        self._check_caller(caller_identity)
        await self._end()
        return "ok"
