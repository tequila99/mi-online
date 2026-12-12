"""The interview director: what the interviewer should do right now (plan S4).

It owns the state (stage, clock, questions already asked) and produces the system
prompt and per-turn notes. It does *not* call the LLM: the live voice loop belongs to
LiveKit and the text loop to :mod:`mockint.application.text_interview`, both drive the
same director, so prompts can be debugged without voice.
"""

from collections.abc import Callable, Sequence
from typing import Literal

from mockint.application.interviewer import build_instructions
from mockint.application.language import is_russian, switch_to_target_language_note
from mockint.application.scenario import StageChange, StageMachine
from mockint.application.turn_recovery import DialogueTurn, repeat_note
from mockint.domain.cv import CVProfile
from mockint.domain.session import InterviewStage, SessionConfig
from mockint.ports import QuestionSource

RequestKind = Literal["repeat"]

_REQUEST_NOTES: dict[RequestKind, str] = {
    "repeat": "The candidate asked you to repeat. Say your last question again, same words.",
}


class InterviewDirector:
    def __init__(
        self,
        config: SessionConfig,
        *,
        clock: Callable[[], float],
        profile: CVProfile | None = None,
        questions: QuestionSource | None = None,
        session_brief: str = "",
        pause_budget_s: float = 0.0,
    ) -> None:
        self._config = config
        self._profile = profile
        self._questions = questions
        self._session_brief = session_brief
        self._machine = StageMachine(
            config.duration_min * 60.0, clock, pause_budget_s=pause_budget_s
        )
        self._asked: list[str] = []

    @property
    def stage(self) -> InterviewStage:
        return self._machine.stage

    @property
    def remaining_s(self) -> float:
        return self._machine.remaining_s

    @property
    def elapsed_s(self) -> float:
        return self._machine.elapsed_s

    @property
    def clock_frozen(self) -> bool:
        return self._machine.clock_frozen

    @property
    def paused_total_s(self) -> float:
        return self._machine.paused_total_s

    def pause(self) -> None:
        self._machine.pause()

    def resume(self) -> None:
        self._machine.resume()

    @property
    def is_over(self) -> bool:
        return self._machine.is_over

    @property
    def started(self) -> bool:
        return self._machine.started

    def start(self) -> StageChange:
        return self._machine.start()

    def tick(self) -> StageChange | None:
        """Call before each interviewer turn and on a timer; returns a change when due."""
        return self._machine.tick() if self.started else None

    def note_asked(self, interviewer_text: str, *, stage: InterviewStage | None = None) -> None:
        """Remember what the interviewer said, so the question bank can avoid repeats.

        ``stage`` is the stage the reply was written for, when known.
        """
        self._asked.append(interviewer_text)
        self._machine.note_interviewer_spoke(stage)

    async def instructions(self) -> str:
        suggestions: list[str] = []
        if self._questions is not None and self.stage is InterviewStage.TECHNICAL:
            suggestions = await self._questions.suggest(
                stage=self.stage,
                scope=self._config.scope,
                tech_level=self._config.tech_level,
                asked=self._asked,
            )
        return build_instructions(
            self._config,
            self.stage,
            profile=self._profile,
            suggestions=suggestions,
            session_brief=self._session_brief,
            stage_remaining_s=self._machine.stage_remaining_s if self.started else None,
        )

    def user_turn_note(self, text: str, language: str | None = None) -> str | None:
        """An extra system note for the reply to this user turn, or ``None``."""
        if is_russian(text, language):
            return switch_to_target_language_note(self._config.interview_language)
        return None

    def request_note(self, kind: RequestKind, *, dialogue: Sequence[DialogueTurn] = ()) -> str:
        # After the interview questions the last reply is an answer or a goodbye, not a question.
        if (
            kind == "repeat"
            and self.stage not in (InterviewStage.CANDIDATE_QUESTIONS, InterviewStage.WRAP_UP)
            and (note := repeat_note(dialogue))
        ):
            return note
        return _REQUEST_NOTES[kind]

    @property
    def asked(self) -> Sequence[str]:
        return tuple(self._asked)
