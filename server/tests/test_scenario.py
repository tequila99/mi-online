import pytest

from mockint.application.language import is_russian
from mockint.application.scenario import (
    STAGE_ORDER,
    WRAP_UP_MIN_S,
    StageMachine,
    stage_starts,
)
from mockint.domain.session import InterviewStage as S


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.mark.parametrize("minutes", [15, 30, 45])
def test_stage_starts_are_ordered_and_leave_time_for_wrap_up(minutes: int) -> None:
    starts = stage_starts(minutes * 60)
    assert list(starts) == list(STAGE_ORDER)
    offsets = list(starts.values())
    assert offsets[0] == 0
    assert offsets == sorted(offsets)
    assert minutes * 60 - starts[S.WRAP_UP] >= WRAP_UP_MIN_S


def test_technical_stage_gets_the_largest_share() -> None:
    starts = stage_starts(30 * 60)
    spans = {
        stage: (starts[nxt] if nxt else 30 * 60) - starts[stage]
        for stage, nxt in zip(STAGE_ORDER, [*STAGE_ORDER[1:], None], strict=True)
    }
    assert max(spans, key=lambda s: spans[s]) is S.TECHNICAL


def test_machine_follows_the_clock_and_never_goes_back() -> None:
    clock = Clock()
    machine = StageMachine(30 * 60, clock)
    first = machine.start()
    assert (first.from_stage, first.to_stage) == (None, S.SMALL_TALK)
    assert machine.tick() is None

    starts = stage_starts(30 * 60)
    clock.now += starts[S.EXPERIENCE] + 1
    change = machine.tick()
    assert change is not None
    assert (change.from_stage, change.to_stage, change.reason) == (
        S.SMALL_TALK,
        S.EXPERIENCE,
        "timer",
    )
    assert machine.tick() is None

    clock.now -= 500  # a clock stepping back must not move the stage back
    assert machine.tick() is None
    assert machine.stage is S.EXPERIENCE


def test_long_gap_skips_stages_in_one_change() -> None:
    clock = Clock()
    machine = StageMachine(15 * 60, clock)
    machine.start()
    clock.now += 15 * 60 - 30
    change = machine.tick()
    assert change is not None
    assert (change.from_stage, change.to_stage) == (S.SMALL_TALK, S.CANDIDATE_QUESTIONS)
    assert not machine.is_over
    clock.now += 31
    assert machine.is_over
    assert machine.remaining_s == 0


def test_tick_before_start_is_an_error() -> None:
    with pytest.raises(RuntimeError):
        StageMachine(60, Clock()).tick()


def test_non_positive_duration_is_rejected() -> None:
    with pytest.raises(ValueError, match="positive"):
        StageMachine(0, Clock())


@pytest.mark.parametrize(
    ("text", "language", "expected"),
    [
        ("Я работал с Postgres пять лет", None, True),
        ("I worked with Postgres for five years", None, False),
        ("ok", None, False),
        ("123 ...", None, False),
        ("I worked with Postgres", "ru", True),  # the STT tag wins
        ("Я работал", "en-US", False),
    ],
)
def test_russian_detection(text: str, language: str | None, expected: bool) -> None:
    assert is_russian(text, language) is expected


def test_candidate_questions_are_held_until_the_interviewer_invites() -> None:
    clock = Clock()
    machine = StageMachine(15 * 60, clock)
    machine.start()
    clock.now += 15 * 60 - 30  # inside the wrap-up window
    machine.tick()
    assert machine.stage is S.CANDIDATE_QUESTIONS
    assert machine.tick() is None
    assert machine.stage is S.CANDIDATE_QUESTIONS

    machine.note_interviewer_spoke()
    change = machine.tick()
    assert change is not None
    assert (change.from_stage, change.to_stage) == (S.CANDIDATE_QUESTIONS, S.WRAP_UP)


def test_interviewer_speech_before_candidate_questions_does_not_count() -> None:
    clock = Clock()
    machine = StageMachine(15 * 60, clock)
    machine.start()
    machine.note_interviewer_spoke()
    clock.now += 15 * 60 - 30
    machine.tick()
    assert machine.tick() is None
    assert machine.stage is S.CANDIDATE_QUESTIONS
