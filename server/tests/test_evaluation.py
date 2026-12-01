import json
import uuid
from collections.abc import AsyncIterator, Sequence
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from mockint.application.evaluation.evaluator import EmptyTranscriptError, Evaluator
from mockint.application.evaluation.progress import compute_progress
from mockint.application.evaluation.prompts import render_transcript
from mockint.application.evaluation.transcript import (
    InterviewTranscript,
    TranscriptError,
    build_transcript,
)
from mockint.domain.common import CEFRLevel, utc_now
from mockint.domain.evaluation import (
    LanguageAnswerEval,
    LanguageEval,
    QuotedIssue,
    TechnicalAnswerEval,
    TechnicalEval,
)
from mockint.domain.events import AgentTurnEvent, StoredEvent, parse_event
from mockint.domain.llm import ChatMessage
from mockint.domain.records import LevelHistoryRecord
from mockint.domain.report import AxisScore, IssueCategory, TopicScore

FIXTURE = Path(__file__).parent / "fixtures" / "session_events.jsonl"
AXIS = AxisScore(score=6, comment="ok")


def fixture_events() -> list[StoredEvent]:
    return [parse_event(line) for line in FIXTURE.read_text().splitlines() if line.strip()]


def test_transcript_from_the_event_log() -> None:
    transcript = build_transcript(fixture_events())
    assert [a.seq for a in transcript.answers] == [3]
    answer = transcript.answers[0]
    assert answer.text == "Uh, it's going good, I am working since morning"
    assert answer.question == "Hi! Thanks for joining. How is your day going?"
    assert transcript.seq_max == 8
    assert not transcript.partial  # the log ends with a timer


def test_interrupted_question_preserves_previous_question() -> None:
    events = fixture_events()
    full = next(event for event in events if isinstance(event, AgentTurnEvent))
    fragment = full.model_copy(
        update={
            "seq": full.seq,
            "payload": full.payload.model_copy(
                update={"text": "And what about", "interrupted": True}
            ),
        }
    )
    events.insert(events.index(full) + 1, fragment)
    transcript = build_transcript(events)
    answer = transcript.answers[0]
    assert answer.question == full.payload.text
    assert answer.cut_off == "And what about"
    prompt = render_transcript(transcript)
    assert f"[Interviewer] {full.payload.text}" in prompt
    assert "[Interviewer, cut off] And what about" in prompt


def test_question_heard_before_interruption_becomes_the_question() -> None:
    events = fixture_events()
    full = next(event for event in events if isinstance(event, AgentTurnEvent))
    payload = full.payload.model_copy(
        update={"text": "How would you shard it? Think about", "interrupted": True}
    )
    events[events.index(full)] = full.model_copy(update={"payload": payload})
    answer = build_transcript(events).answers[0]
    assert answer.question == "How would you shard it?"
    assert answer.cut_off == "Think about"


def test_finished_reply_without_question_mark_is_the_question() -> None:
    events = fixture_events()
    full = next(event for event in events if isinstance(event, AgentTurnEvent))
    text = "Imagine a queue with millions of messages. Design a retry strategy."
    payload = full.payload.model_copy(update={"text": text})
    events[events.index(full)] = full.model_copy(update={"payload": payload})
    assert build_transcript(events).answers[0].question == text


def test_transcript_is_partial_without_wrap_up() -> None:
    events = [e for e in fixture_events() if e.type != "session_ended"]
    assert build_transcript(events).partial


def test_transcript_needs_session_started() -> None:
    events = [e for e in fixture_events() if e.type != "session_started"]
    with pytest.raises(TranscriptError):
        build_transcript(events)


def test_blank_answers_are_skipped() -> None:
    raw = [json.loads(line) for line in FIXTURE.read_text().splitlines() if line.strip()]
    for e in raw:
        if e["type"] == "user_turn":
            e["payload"]["text"] = "   "
            e["payload"]["words"] = []
    assert build_transcript([parse_event(e) for e in raw]).answers == []


class FakeLLM:
    def __init__(self, language: LanguageEval, technical: TechnicalEval) -> None:
        self.language, self.technical = language, technical
        self.calls: list[tuple[str, list[ChatMessage]]] = []

    async def complete(
        self,
        messages: Sequence[ChatMessage],
        *,
        model: str,
        response_schema: type[BaseModel] | None = None,
    ) -> Any:
        self.calls.append((model, list(messages)))
        return self.language if response_schema is LanguageEval else self.technical

    def stream(self, messages: Sequence[ChatMessage], *, model: str) -> AsyncIterator[str]:
        raise NotImplementedError


def _issue(quote: str, category: IssueCategory = IssueCategory.GRAMMAR) -> QuotedIssue:
    return QuotedIssue(quote=quote, category=category, correction="fixed", explanation="because")


def _language(*issues: QuotedIssue) -> LanguageEval:
    return LanguageEval(
        cefr=CEFRLevel.B1,
        grammar=AXIS,
        vocabulary=AXIS,
        appropriateness=AXIS,
        fluency=AXIS,
        answers=[
            LanguageAnswerEval(
                turn_seq=3, issues=list(issues), better_phrasing="In your place I would say: ..."
            ),
            LanguageAnswerEval(turn_seq=999, issues=[_issue("ghost")]),  # no such answer
        ],
    )


TECH = TechnicalEval(
    topics=[TopicScore(topic="postgres", score=7, comment="solid")],
    answers=[TechnicalAnswerEval(turn_seq=3, missed_points=["Did not mention indexes"])],
)


def _evaluator(llm: FakeLLM) -> Evaluator:
    return Evaluator(llm, language_model="lang/m", technical_model="tech/m")


async def test_evaluator_merges_passes_and_computes_spans() -> None:
    llm = FakeLLM(_language(_issue("I am working since")), TECH)
    report = await _evaluator(llm).evaluate(build_transcript(fixture_events()))

    review = report.answers[0]
    issue = review.issues[0]
    assert review.text[issue.start : issue.end] == "I am working since"
    assert review.missed_points == ["Did not mention indexes"]
    assert review.better_phrasing is not None
    assert len(report.answers) == 1  # the invented seq 999 is ignored
    assert report.language.cefr is CEFRLevel.B1
    assert report.technical[0].topic == "postgres"
    assert report.meta.language_pass.model == "lang/m"
    assert report.meta.technical_pass.model == "tech/m"
    assert report.meta.based_on_event_seq_max == 8
    assert not report.meta.partial
    assert report.progress is None


async def test_passes_are_independent_calls_with_their_own_model() -> None:
    llm = FakeLLM(_language(), TECH)
    await _evaluator(llm).evaluate(build_transcript(fixture_events()))
    assert sorted(m for m, _ in llm.calls) == ["lang/m", "tech/m"]
    prompts = {m: msgs[0].content for m, msgs in llm.calls}
    assert "examiner of English" in prompts["lang/m"]
    assert "senior engineer" in prompts["tech/m"]
    user_text = llm.calls[0][1][1].content
    assert "[Answer seq=3]" in user_text
    assert "[Interviewer] Hi! Thanks for joining" in user_text


async def test_unlocatable_and_pronunciation_issues_are_dropped() -> None:
    llm = FakeLLM(
        _language(
            _issue("a phrase that is not there"),
            _issue("going good", IssueCategory.PRONUNCIATION),
            _issue("going good", IssueCategory.GRAMMAR),
        ),
        TECH,
    )
    report = await _evaluator(llm).evaluate(build_transcript(fixture_events()))
    issues = report.answers[0].issues
    assert [i.category for i in issues] == [IssueCategory.GRAMMAR]
    assert report.answers[0].text[issues[0].start : issues[0].end] == "going good"


async def test_issues_are_sorted_and_repeated_quotes_move_forward() -> None:
    transcript = build_transcript(fixture_events())
    text = "I go there. I go home."
    transcript = InterviewTranscript(
        session_id=transcript.session_id,
        user_id=transcript.user_id,
        config=transcript.config,
        answers=[type(transcript.answers[0])(3, text, None, "en")],
        seq_max=3,
        partial=True,
    )
    llm = FakeLLM(_language(_issue("home"), _issue("I go"), _issue("I go")), TECH)
    report = await _evaluator(llm).evaluate(transcript)
    spans = [(i.start, i.end) for i in report.answers[0].issues]
    assert spans == [(0, 4), (12, 16), (17, 21)]
    assert report.meta.partial


async def test_empty_transcript_never_calls_the_llm() -> None:
    transcript = build_transcript(fixture_events())
    empty = InterviewTranscript(
        transcript.session_id, transcript.user_id, transcript.config, [], 1, True
    )
    llm = FakeLLM(_language(), TECH)
    with pytest.raises(EmptyTranscriptError):
        await _evaluator(llm).evaluate(empty)
    assert llm.calls == []


def _entry(
    session_id: uuid.UUID, kind: str, subject: str, value: str, score: float | None, age_h: int
) -> LevelHistoryRecord:
    return LevelHistoryRecord.model_validate(
        {
            "id": uuid.uuid4(),
            "user_id": uuid.uuid4(),
            "session_id": session_id,
            "kind": kind,
            "subject": subject,
            "value": value,
            "score": score,
            "recorded_at": utc_now() - timedelta(hours=age_h),
        }
    )


def test_progress_needs_history_from_other_sessions() -> None:
    current = uuid.uuid4()
    topics = [TopicScore(topic="postgres", score=7, comment="")]
    assert compute_progress([], session_id=current, cefr=CEFRLevel.B2, topics=topics) is None
    own = [_entry(current, "language", "cefr", "B1", None, 1)]
    assert compute_progress(own, session_id=current, cefr=CEFRLevel.B2, topics=topics) is None


@pytest.mark.parametrize(
    ("previous", "current", "change"),
    [("B1", CEFRLevel.B2, "up"), ("B2", CEFRLevel.B2, "same"), ("C1", CEFRLevel.B2, "down")],
)
def test_progress_cefr_direction(previous: str, current: CEFRLevel, change: str) -> None:
    old = uuid.uuid4()
    history = [_entry(old, "language", "cefr", previous, None, 5)]
    progress = compute_progress(history, session_id=uuid.uuid4(), cefr=current, topics=[])
    assert progress is not None
    assert progress.previous_cefr == CEFRLevel(previous)
    assert progress.cefr_change == change
    assert progress.sessions_compared == 1


def test_progress_uses_the_latest_earlier_values() -> None:
    a, b = uuid.uuid4(), uuid.uuid4()
    history = [
        _entry(a, "language", "cefr", "A2", None, 48),
        _entry(a, "technical", "postgres", "3", 3.0, 48),
        _entry(b, "language", "cefr", "B1", None, 24),
        _entry(b, "technical", "postgres", "5", 5.0, 24),
        _entry(b, "technical", "redis", "4", 4.0, 24),
    ]
    topics = [
        TopicScore(topic="postgres", score=8, comment=""),
        TopicScore(topic="kafka", score=6, comment=""),  # never seen before: no comparison
    ]
    progress = compute_progress(history, session_id=uuid.uuid4(), cefr=CEFRLevel.B2, topics=topics)
    assert progress is not None
    assert progress.previous_cefr is CEFRLevel.B1
    assert [(t.topic, t.previous_score, t.current_score) for t in progress.topics] == [
        ("postgres", 5, 8)
    ]
    assert progress.sessions_compared == 2
