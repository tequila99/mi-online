from dataclasses import dataclass

import pytest

from mockint.agent.farewell import Farewell
from mockint.application.interviewer import CLOSING_PHRASE, is_farewell


@dataclass
class State:
    agent_state: str = "listening"
    user_state: str = "listening"


@pytest.mark.parametrize(
    "text",
    [
        CLOSING_PHRASE,
        CLOSING_PHRASE.upper(),
        "“Thanks for your time, this interview is finished. Goodbye!”",
        "Okay. Thanks for your time, this interview is finished, goodbye.",
    ],
)
def test_farewell_formula(text: str) -> None:
    assert is_farewell(text)


@pytest.mark.parametrize(
    "text", ["Goodbye", "Is this interview finished?", "Thanks for your time."]
)
def test_other_text_is_not_farewell(text: str) -> None:
    assert not is_farewell(text)


class Harness:
    def __init__(self) -> None:
        self.now = 0.0
        self.finished = 0
        self.replies = 0
        self.triggers: list[str] = []
        self.state = State()
        self.policy = Farewell(
            clock=lambda: self.now,
            finish=self.finish,
            say_goodbye=self.say_goodbye,
            on_closing=self.triggers.append,
        )

    async def finish(self) -> None:
        self.finished += 1

    def say_goodbye(self) -> None:
        self.replies += 1

    async def tick(self, at: float, *, over: bool = False, wrap_up: bool = True) -> bool:
        self.now = at
        return await self.policy.tick(self.state, wrap_up=wrap_up, over=over)


@pytest.mark.parametrize("interrupted", [False, True])
async def test_committed_farewell_waits_grace_and_finishes(interrupted: bool) -> None:
    h = Harness()
    h.policy.committed(interrupted=interrupted)
    h.policy.committed(interrupted=interrupted)
    assert not await h.tick(2.9)
    assert await h.tick(3)
    assert h.finished == 1
    assert h.replies == 0
    assert h.triggers == ["reply_interrupted" if interrupted else "farewell_reply"]


async def test_goodbye_from_candidate_is_bounded() -> None:
    h = Harness()
    h.policy.committed(interrupted=False)
    h.state.user_state = "speaking"
    assert not await h.tick(3)
    assert not await h.tick(10)
    assert await h.tick(11)


async def test_finish_after_candidate_stops_speaking() -> None:
    h = Harness()
    h.policy.committed(interrupted=False)
    h.state.user_state = "speaking"
    assert not await h.tick(3)
    h.state.user_state = "listening"
    assert await h.tick(4)


async def test_silence_only_triggers_one_proactive_reply_in_wrap_up() -> None:
    h = Harness()
    await h.tick(0, wrap_up=False)
    await h.tick(20, wrap_up=False)
    assert h.replies == 0
    await h.tick(21)
    await h.tick(35)
    assert h.replies == 0
    await h.tick(36)
    await h.tick(40)
    assert h.replies == 1
    assert not h.policy.closing  # generation alone must not end the interview
    h.policy.committed(interrupted=False)
    assert h.triggers == ["proactive"]
    assert await h.tick(43)


async def test_candidate_speech_resets_silence_window() -> None:
    h = Harness()
    await h.tick(0)
    h.state.user_state = "speaking"
    await h.tick(14)
    h.state.user_state = "listening"
    await h.tick(15)
    await h.tick(29)
    assert h.replies == 0


async def test_hard_boundary_waits_at_most_eight_seconds_for_speech() -> None:
    h = Harness()
    h.state.agent_state = "speaking"
    assert not await h.tick(20, over=True)
    assert not await h.tick(27, over=True)
    assert await h.tick(28, over=True)


async def test_hard_boundary_preserves_farewell_grace_and_candidate_answer() -> None:
    h = Harness()
    h.policy.committed(interrupted=False)
    assert not await h.tick(1, over=True)
    h.state.user_state = "speaking"
    assert not await h.tick(3, over=True)
    assert await h.tick(11, over=True)


async def test_reset_idle_forgets_silence_before_the_drop() -> None:
    h = Harness()
    await h.tick(0)
    await h.tick(14)
    h.policy.reset_idle()
    await h.tick(100)  # a long pause in between must not count as silence
    assert h.replies == 0
    await h.tick(114)
    assert h.replies == 0
    await h.tick(116)
    assert h.replies == 1
