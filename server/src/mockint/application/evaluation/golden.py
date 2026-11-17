"""Golden set: hand-labelled transcripts for regression-testing the evaluator prompts.

A case says what a correct evaluation must roughly look like (CEFR range, errors that must
be caught, how strong the technical content is). It is a smoke net for prompt changes, not
a proof of accuracy; run it against the real models with ``make eval-golden``.
"""

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime

from pydantic import Field, model_validator

from mockint.application.evaluation.transcript import Answer, InterviewTranscript
from mockint.domain.common import CEFRLevel, StrictModel
from mockint.domain.report import IssueCategory, Report
from mockint.domain.session import SessionConfig


class GoldenTurn(StrictModel):
    question: str
    answer: str


class ExpectedIssue(StrictModel):
    turn: int = Field(ge=0, description="Index in `turns`")
    quote: str
    category: IssueCategory


class Expectation(StrictModel):
    cefr: tuple[CEFRLevel, CEFRLevel] = Field(description="Acceptable range, inclusive")
    issues: list[ExpectedIssue] = Field(default_factory=list)
    tech_avg: tuple[float, float] | None = Field(
        description="Acceptable range of the mean topic score; null when nothing technical "
        "was discussed and no topic may be scored"
    )


class GoldenCase(StrictModel):
    id: str
    config: SessionConfig
    turns: list[GoldenTurn]
    expect: Expectation

    @model_validator(mode="after")
    def _check(self) -> "GoldenCase":
        for exp in self.expect.issues:
            if exp.turn >= len(self.turns):
                raise ValueError(f"{self.id}: issue turn {exp.turn} is out of range")
            if exp.quote not in self.turns[exp.turn].answer:
                raise ValueError(f"{self.id}: quote {exp.quote!r} is not in the answer")
        return self

    def transcript(self) -> InterviewTranscript:
        """seq 1, 2, 3... for answers; the questions sit between them in the log."""
        session_id, user_id = uuid.uuid4(), uuid.uuid4()
        answers = [
            Answer(seq=i * 2 + 1, text=t.answer, question=t.question, language="en")
            for i, t in enumerate(self.turns)
        ]
        return InterviewTranscript(
            session_id=session_id,
            user_id=user_id,
            config=self.config.snapshot(),
            answers=answers,
            seq_max=len(self.turns) * 2,
            partial=False,
        )

    def seq_of(self, turn: int) -> int:
        return turn * 2 + 1


@dataclass(frozen=True, slots=True)
class CaseResult:
    case_id: str
    cefr_ok: bool
    cefr: CEFRLevel
    issues_expected: int
    issues_found: int
    tech_ok: bool
    tech_avg: float
    issues_reported: int
    missed: list[str] = field(default_factory=list)

    @property
    def recall(self) -> float:
        return 1.0 if self.issues_expected == 0 else self.issues_found / self.issues_expected


def score_case(case: GoldenCase, report: Report) -> CaseResult:
    order = list(CEFRLevel)
    low, high = (order.index(c) for c in case.expect.cefr)
    cefr_ok = low <= order.index(report.language.cefr) <= high

    by_seq = {a.turn_seq: a for a in report.answers}
    found = 0
    missed: list[str] = []
    for exp in case.expect.issues:
        answer = by_seq.get(case.seq_of(exp.turn))
        start = case.turns[exp.turn].answer.find(exp.quote)
        end = start + len(exp.quote)
        # Caught when some reported issue overlaps the labelled phrase.
        hit = answer is not None and any(i.start < end and i.end > start for i in answer.issues)
        if hit:
            found += 1
        else:
            missed.append(exp.quote)

    scores = [t.score for t in report.technical]
    avg = sum(scores) / len(scores) if scores else 0.0
    if case.expect.tech_avg is None:
        tech_ok = not scores
    else:
        tech_ok = case.expect.tech_avg[0] <= avg <= case.expect.tech_avg[1]
    return CaseResult(
        case.id,
        cefr_ok,
        report.language.cefr,
        len(case.expect.issues),
        found,
        tech_ok,
        avg,
        sum(len(a.issues) for a in report.answers),
        missed,
    )


def utc_stamp() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d %H:%M")
