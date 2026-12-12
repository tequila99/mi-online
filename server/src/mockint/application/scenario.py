"""Interview scenario as a finite state machine in code (plan S4).

The LLM leads the conversation *inside* a stage; stage changes belong to this module
and are driven by the clock only. Stages run in a fixed order and never go back.
The candidate-questions stage is never skipped: it lasts until the interviewer has spoken
in it, so a candidate always gets the chance to ask before the goodbye.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from mockint.domain.session import InterviewStage

STAGE_ORDER: tuple[InterviewStage, ...] = (
    InterviewStage.SMALL_TALK,
    InterviewStage.EXPERIENCE,
    InterviewStage.TECHNICAL,
    InterviewStage.CANDIDATE_QUESTIONS,
    InterviewStage.WRAP_UP,
)

# Share of the interview before the wrap-up; normalised, so only the proportions matter.
_BODY_SHARE: dict[InterviewStage, float] = {
    InterviewStage.SMALL_TALK: 0.07,
    InterviewStage.EXPERIENCE: 0.20,
    InterviewStage.TECHNICAL: 0.53,
    InterviewStage.CANDIDATE_QUESTIONS: 0.10,
}
WRAP_UP_SHARE = 0.10
WRAP_UP_MIN_S = 60.0
"""The closing starts at least this long before the end: the "soft ending"."""


def stage_starts(duration_s: float) -> dict[InterviewStage, float]:
    """Offset in seconds at which each stage begins."""
    wrap_s = min(max(WRAP_UP_MIN_S, duration_s * WRAP_UP_SHARE), duration_s)
    body_s = duration_s - wrap_s
    total = sum(_BODY_SHARE.values())
    starts: dict[InterviewStage, float] = {}
    at = 0.0
    for stage in STAGE_ORDER[:-1]:
        starts[stage] = at
        at += body_s * _BODY_SHARE[stage] / total
    starts[InterviewStage.WRAP_UP] = body_s
    return starts


@dataclass(frozen=True, slots=True)
class StageChange:
    from_stage: InterviewStage | None
    to_stage: InterviewStage
    reason: Literal["timer", "agent", "user"]
    offset_s: float


class StageMachine:
    """Which stage the interview is in, given the elapsed time."""

    def __init__(
        self, duration_s: float, clock: Callable[[], float], *, pause_budget_s: float = 0.0
    ) -> None:
        if duration_s <= 0:
            raise ValueError("duration must be positive")
        self.duration_s = duration_s
        self._clock = clock
        self._pause_budget_s = max(0.0, pause_budget_s)
        self._t0: float | None = None
        self._paused_since: float | None = None
        self._paused_total = 0.0
        self._starts = stage_starts(duration_s)
        self._stage: InterviewStage | None = None
        self._questions_invited = False

    @property
    def stage(self) -> InterviewStage:
        """The current stage; the first one before :meth:`start`."""
        return self._stage or STAGE_ORDER[0]

    @property
    def paused_total_s(self) -> float:
        """How much of the pauses the clock has forgiven so far (capped by the budget)."""
        current = 0.0 if self._paused_since is None else self._clock() - self._paused_since
        return min(self._paused_total + max(0.0, current), self._pause_budget_s)

    @property
    def clock_frozen(self) -> bool:
        """Paused and the pause budget is not used up: the interview time stands still."""
        return (
            self._paused_since is not None
            and self._paused_total + (self._clock() - self._paused_since) < self._pause_budget_s
        )

    @property
    def elapsed_s(self) -> float:
        if self._t0 is None:
            return 0.0
        return max(0.0, self._clock() - self._t0 - self.paused_total_s)

    @property
    def remaining_s(self) -> float:
        return max(0.0, self.duration_s - self.elapsed_s)

    @property
    def stage_remaining_s(self) -> float:
        """Time until the next stage is due by the clock; zero in the last stage."""
        index = STAGE_ORDER.index(self.stage)
        if index + 1 == len(STAGE_ORDER):
            return 0.0
        return max(0.0, self._starts[STAGE_ORDER[index + 1]] - self.elapsed_s)

    @property
    def is_over(self) -> bool:
        return self._t0 is not None and self.elapsed_s >= self.duration_s

    @property
    def started(self) -> bool:
        return self._t0 is not None

    def start(self) -> StageChange:
        self._t0 = self._clock()
        self._stage = STAGE_ORDER[0]
        return StageChange(None, self._stage, "timer", 0.0)

    def pause(self) -> None:
        """Stop the clock (the candidate is away); no-op before start and when already paused."""
        if self._t0 is not None and self._paused_since is None:
            self._paused_since = self._clock()

    def resume(self) -> None:
        if self._paused_since is not None:
            self._paused_total += max(0.0, self._clock() - self._paused_since)
            self._paused_since = None

    def note_interviewer_spoke(self, written_for: InterviewStage | None = None) -> None:
        """The interviewer said something; in the candidate-questions stage that is the invite.

        A reply written with an earlier stage's instructions (a technical question that
        finishes after the stage changed) is not an invite. ``None``: assume the current stage.
        """
        if self._stage is InterviewStage.CANDIDATE_QUESTIONS and written_for in (
            None,
            InterviewStage.CANDIDATE_QUESTIONS,
        ):
            self._questions_invited = True

    def tick(self) -> StageChange | None:
        """Move to the stage the clock calls for. A long gap skips stages in one change."""
        if self._stage is None:
            raise RuntimeError("start() the machine first")
        elapsed = self.elapsed_s
        target = max(
            (s for s in STAGE_ORDER if self._starts[s] <= elapsed),
            key=STAGE_ORDER.index,
        )
        if target is InterviewStage.WRAP_UP and not self._questions_invited:
            # Never jump over the candidate's questions, and do not leave them before the invite.
            target = InterviewStage.CANDIDATE_QUESTIONS
        if STAGE_ORDER.index(target) <= STAGE_ORDER.index(self._stage):
            return None
        change = StageChange(self._stage, target, "timer", elapsed)
        self._stage = target
        return change
