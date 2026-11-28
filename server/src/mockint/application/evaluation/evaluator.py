"""Two independent LLM passes, merged into a :class:`Report` by code (plan S6)."""

import asyncio
from collections.abc import Callable, Sequence
from datetime import datetime
from uuid import UUID, uuid4

from mockint.application.evaluation.prompts import (
    LANGUAGE_PROMPT_VERSION,
    LANGUAGE_SYSTEM,
    TECHNICAL_PROMPT_VERSION,
    TECHNICAL_SYSTEM,
    render_transcript,
)
from mockint.application.evaluation.transcript import InterviewTranscript
from mockint.domain.common import utc_now
from mockint.domain.evaluation import LanguageEval, QuotedIssue, TechnicalEval
from mockint.domain.llm import ChatMessage
from mockint.domain.report import (
    AnswerReview,
    Issue,
    IssueCategory,
    LanguageAssessment,
    PassInfo,
    Report,
    ReportMeta,
    find_span,
)
from mockint.ports import ChatLLM


class EmptyTranscriptError(ValueError):
    """The candidate said nothing that can be evaluated."""


class Evaluator:
    def __init__(
        self,
        llm: ChatLLM,
        *,
        language_model: str,
        technical_model: str,
        technical_llm: ChatLLM | None = None,
        new_id: Callable[[], UUID] = uuid4,
        now: Callable[[], datetime] = utc_now,
    ) -> None:
        self._llm = llm
        # A separate client for the second pass: independent passes share no connection.
        self._technical_llm = technical_llm or llm
        self._language_model = language_model
        self._technical_model = technical_model
        self._new_id = new_id
        self._now = now

    async def evaluate(self, transcript: InterviewTranscript) -> Report:
        if not transcript.answers:
            raise EmptyTranscriptError("the candidate gave no answers")
        text = render_transcript(transcript)
        language, technical = await asyncio.gather(
            self._llm.complete(
                [
                    ChatMessage(role="system", content=LANGUAGE_SYSTEM),
                    ChatMessage(role="user", content=text),
                ],
                model=self._language_model,
                response_schema=LanguageEval,
            ),
            self._technical_llm.complete(
                [
                    ChatMessage(role="system", content=TECHNICAL_SYSTEM),
                    ChatMessage(role="user", content=text),
                ],
                model=self._technical_model,
                response_schema=TechnicalEval,
            ),
        )
        return self._merge(transcript, language, technical)

    def _merge(
        self, transcript: InterviewTranscript, language: LanguageEval, technical: TechnicalEval
    ) -> Report:
        lang_by_seq = {a.turn_seq: a for a in language.answers}
        tech_by_seq = {a.turn_seq: a for a in technical.answers}
        answers: list[AnswerReview] = []
        for answer in transcript.answers:
            lang = lang_by_seq.get(answer.seq)
            tech = tech_by_seq.get(answer.seq)
            answers.append(
                AnswerReview(
                    turn_seq=answer.seq,
                    text=answer.text,
                    issues=_locate_issues(answer.text, lang.issues) if lang else [],
                    better_phrasing=lang.better_phrasing if lang else None,
                    missed_points=tech.missed_points if tech else [],
                )
            )
        return Report(
            meta=ReportMeta(
                evaluation_id=self._new_id(),
                session_id=transcript.session_id,
                user_id=transcript.user_id,
                created_at=self._now(),
                interview_language=transcript.config.interview_language,
                partial=transcript.partial,
                based_on_event_seq_max=transcript.seq_max,
                language_pass=PassInfo(
                    prompt_version=LANGUAGE_PROMPT_VERSION, model=self._language_model
                ),
                technical_pass=PassInfo(
                    prompt_version=TECHNICAL_PROMPT_VERSION, model=self._technical_model
                ),
            ),
            language=LanguageAssessment(
                cefr=language.cefr,
                grammar=language.grammar,
                vocabulary=language.vocabulary,
                appropriateness=language.appropriateness,
                fluency=language.fluency,
            ),
            technical=technical.topics,
            answers=answers,
        )


def _locate_issues(text: str, quoted: Sequence[QuotedIssue]) -> list[Issue]:
    """Turn quotes into spans. A quote that is not in the text is dropped, not guessed."""
    issues: list[Issue] = []
    cursor: dict[str, int] = {}  # the same quote twice maps to its next occurrence
    for q in quoted:
        if q.category is IssueCategory.PRONUNCIATION:
            continue  # not assessable from text (MVP)
        span = find_span(text, q.quote, cursor.get(q.quote, 0))
        if span is None:
            continue
        cursor[q.quote] = span[1]
        issues.append(
            Issue(
                start=span[0],
                end=span[1],
                category=q.category,
                correction=q.correction,
                explanation=q.explanation,
            )
        )
    return sorted(issues, key=lambda i: (i.start, i.end))
