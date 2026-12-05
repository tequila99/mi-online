"""Commands the candidate's client sends to the agent over LiveKit RPC (plan S5).

Free of LiveKit imports: the worker adapts these to ``register_rpc_method``. Only the
candidate may call them; anyone else in the room is refused.
"""

import logging
from collections.abc import Awaitable, Callable, Sequence
from typing import Literal

from pydantic import BaseModel, ValidationError

from mockint.agent.recorder import SessionRecorder
from mockint.application.director import InterviewDirector, RequestKind
from mockint.application.turn_recovery import DialogueTurn

logger = logging.getLogger(__name__)


class ControlError(Exception):
    """A command the agent refuses; the message goes back to the caller."""


class _RequestPayload(BaseModel):
    kind: Literal["repeat"]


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
    ) -> None:
        self._candidate = candidate_identity
        self._director = director
        self._recorder = recorder
        self._reply = reply
        self._end = end
        self._dialogue = dialogue
        self._can_reply = can_reply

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
            return "ok"
        self._recorder.on_user_request(kind)
        dialogue = self._dialogue() if self._dialogue is not None else ()
        self._reply(self._director.request_note(kind, dialogue=dialogue))
        return "ok"

    async def end(self, caller_identity: str) -> str:
        """The candidate ends the interview on purpose: no reconnect window."""
        self._check_caller(caller_identity)
        await self._end()
        return "ok"
