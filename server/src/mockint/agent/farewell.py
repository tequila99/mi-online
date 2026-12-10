"""Closing policy independent of LiveKit; driven by the session's speech states."""

from collections.abc import Awaitable, Callable
from typing import Literal, Protocol

ClosingTrigger = Literal["farewell_reply", "reply_interrupted", "proactive"]


class SpeechState(Protocol):
    @property
    def agent_state(self) -> str: ...

    @property
    def user_state(self) -> str: ...


class Farewell:
    def __init__(
        self,
        *,
        clock: Callable[[], float],
        finish: Callable[[], Awaitable[None]],
        say_goodbye: Callable[[], object],
        on_closing: Callable[[ClosingTrigger], None],
        grace_s: float = 3,
        max_wait_s: float = 8,
        idle_s: float = 15,
    ) -> None:
        self._clock = clock
        self._finish = finish
        self._say_goodbye = say_goodbye
        self._on_closing = on_closing
        self._grace_s = grace_s
        self._max_wait_s = max_wait_s
        self._idle_s = idle_s
        self.closing = False
        self._quiet_since: float | None = None
        self._closing_at: float | None = None
        self._proactive = False
        self._over_since: float | None = None

    def reset_idle(self) -> None:
        """Forget accumulated silence, e.g. when the candidate was away and just came back."""
        self._quiet_since = None
        self._over_since = None

    def committed(self, *, interrupted: bool) -> None:
        if self.closing:
            return
        self.closing = True
        self._closing_at = self._clock()
        self._on_closing(
            "reply_interrupted"
            if interrupted
            else "proactive"
            if self._proactive
            else "farewell_reply"
        )

    async def tick(self, state: SpeechState, *, wrap_up: bool, over: bool) -> bool:
        """Return true once finish has been requested."""
        now = self._clock()
        if self.closing:
            assert self._closing_at is not None
            elapsed = now - self._closing_at
            if elapsed >= self._grace_s and (
                state.user_state != "speaking" or elapsed >= self._grace_s + self._max_wait_s
            ):
                await self._finish()
                return True
            return False
        elif wrap_up and not over:
            if state.agent_state == "listening" and state.user_state != "speaking":
                if self._quiet_since is None:
                    self._quiet_since = now
                if now - self._quiet_since >= self._idle_s and not self._proactive:
                    self._proactive = True
                    self._say_goodbye()
            else:
                self._quiet_since = None
        else:
            self._quiet_since = None
        if over:
            # At the hard boundary allow an in-flight reply a bounded time to finish.
            if state.agent_state in ("speaking", "thinking"):
                if self._over_since is None:
                    self._over_since = now
                if now - self._over_since < self._max_wait_s:
                    return False
            await self._finish()
            return True
        return False
