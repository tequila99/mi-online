import pytest

from mockint.application.turn_recovery import (
    DialogueTurn,
    continuation_note,
    last_complete_question,
    repeat_note,
)
from mockint.domain.session import InterviewStage


def test_split_answer_then_interrupted_follow_up() -> None:
    turns = [
        DialogueTurn("assistant", "How do you prevent duplicate orders?"),
        DialogueTurn("user", "I use idempotency keys."),
        DialogueTurn("user", "And return the first result."),
    ]
    note = continuation_note(turns, InterviewStage.TECHNICAL)
    assert note is not None
    assert note.kind == "split"
    assert "last 2 messages" in note.text
    turns += [
        DialogueTurn("assistant", "If two users try to", interrupted=True),
        DialogueTurn("user", "Repeat, please."),
    ]
    note = continuation_note(turns, InterviewStage.TECHNICAL)
    assert note is not None
    assert note.kind == "interrupted"
    assert "next question" in note.text
    assert "If two users try to" in note.text
    assert last_complete_question(turns) == "How do you prevent duplicate orders?"


@pytest.mark.parametrize("stage", [InterviewStage.CANDIDATE_QUESTIONS, InterviewStage.WRAP_UP])
def test_interruption_after_technical_stage(stage: InterviewStage) -> None:
    turns = [
        DialogueTurn("assistant", "What about", True),
        DialogueTurn("user", "How big is the team?"),
    ]
    note = continuation_note(turns, stage)
    assert note is not None
    assert "Do not ask new interview questions" in note.text
    assert "next question" not in note.text


def test_complete_exchange_has_no_note() -> None:
    turns = [DialogueTurn("assistant", "Describe the schema."), DialogueTurn("user", "Two tables.")]
    assert last_complete_question(turns) == "Describe the schema."
    assert continuation_note(turns, InterviewStage.TECHNICAL) is None


def test_question_heard_before_interruption_is_complete() -> None:
    turns = [
        DialogueTurn("assistant", "How do you prevent duplicate orders?"),
        DialogueTurn("user", "Idempotency keys."),
        DialogueTurn("assistant", "Good. How would you shard it? Think about", interrupted=True),
        DialogueTurn("assistant", "Describe the schema of", interrupted=True),
    ]
    assert last_complete_question(turns) == "Good. How would you shard it?"


def test_repeat_finishes_a_new_question_cut_off_midway() -> None:
    answered = [
        DialogueTurn("assistant", "How do you prevent duplicate orders?"),
        DialogueTurn("user", "Idempotency keys."),
    ]
    note = repeat_note([*answered, DialogueTurn("assistant", "If two users try to", True)])
    assert note is not None
    assert "If two users try to" in note
    assert "duplicate orders" not in note
    note = repeat_note([*answered, DialogueTurn("assistant", "Good. Why keys? Also", True)])
    assert note is not None
    assert '"Good. Why keys?"' in note
    note = repeat_note(answered)
    assert note is not None
    assert '"How do you prevent duplicate orders?"' in note
