"""An interview transcript rebuilt from the session event log (plan D7)."""

from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from mockint.application.turn_recovery import complete_question
from mockint.domain.events import (
    AgentTurnEvent,
    SessionEndedEvent,
    SessionStartedEvent,
    StageChangedEvent,
    StoredEvent,
    UserTurnEvent,
)
from mockint.domain.session import InterviewStage, SessionConfigSnapshot


class TranscriptError(ValueError):
    """The log cannot be turned into a transcript."""


@dataclass(frozen=True, slots=True)
class Answer:
    seq: int
    text: str
    question: str | None
    language: str
    cut_off: str | None = None


@dataclass(frozen=True, slots=True)
class InterviewTranscript:
    session_id: UUID
    user_id: UUID
    config: SessionConfigSnapshot
    answers: list[Answer]
    seq_max: int
    partial: bool
    """The interview ended early or was cut off: it never reached the wrap-up stage."""


def build_transcript(events: Sequence[StoredEvent]) -> InterviewTranscript:
    started = next((e for e in events if isinstance(e, SessionStartedEvent)), None)
    if started is None:
        raise TranscriptError("the log has no session_started event")

    answers: list[Answer] = []
    last_question: str | None = None
    cut_off: str | None = None
    reached_wrap_up = False
    for event in sorted(events, key=lambda e: e.seq):
        if isinstance(event, AgentTurnEvent):
            text = event.payload.text.strip()
            if event.payload.interrupted:
                if question := complete_question(text, interrupted=True):
                    last_question = question
                    cut_off = text[len(question) :].strip() or None
                else:
                    cut_off = text or cut_off
            elif text:
                cut_off = None
                # A finished reply is the question even without "?": "Design a retry strategy."
                last_question = text
        elif isinstance(event, UserTurnEvent):
            text = event.payload.text.strip()
            if text:
                answers.append(
                    Answer(event.seq, text, last_question, event.payload.language, cut_off)
                )
                cut_off = None  # the rest of a split answer follows the same fragment
        elif isinstance(event, StageChangedEvent):
            reached_wrap_up = reached_wrap_up or event.payload.to_stage is InterviewStage.WRAP_UP
        elif isinstance(event, SessionEndedEvent):
            reached_wrap_up = reached_wrap_up or event.payload.reason == "timer"

    return InterviewTranscript(
        session_id=started.session_id,
        user_id=started.payload.user_id,
        config=started.payload.config,
        answers=answers,
        seq_max=max(e.seq for e in events),
        partial=not reached_wrap_up,
    )
