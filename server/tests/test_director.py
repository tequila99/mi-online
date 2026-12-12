from collections.abc import AsyncIterator, Sequence
from typing import Any

import pytest

from mockint.adapters.null_question_source import NullQuestionSource
from mockint.application.director import InterviewDirector
from mockint.application.interviewer import build_instructions
from mockint.application.scenario import stage_starts
from mockint.application.text_interview import TextInterview
from mockint.application.turn_recovery import DialogueTurn
from mockint.domain.cv import CVProfile, CVProject
from mockint.domain.llm import ChatMessage
from mockint.domain.session import InterviewMode, InterviewStage, SessionConfig, TechLevel
from mockint.ports import QuestionSource
from tests.test_scenario import Clock

_null: type[QuestionSource] = NullQuestionSource


def _config(**overrides: Any) -> SessionConfig:
    data: dict[str, Any] = {
        "scope": ["postgres", "system design"],
        "tech_level": "senior",
        "language_level": "B1",
        "duration_min": 30,
    }
    return SessionConfig.model_validate({**data, **overrides})


PROFILE = CVProfile(
    grade=TechLevel.SENIOR,
    stack=["python", "postgres"],
    years_experience=8,
    summary="Backend engineer.",
    projects=[CVProject(name="Billing", description="Payments core.", technologies=["kafka"])],
)


def test_prompt_contains_every_part() -> None:
    text = build_instructions(_config(), InterviewStage.TECHNICAL, profile=PROFILE)
    assert "postgres, system design" in text
    assert "Stage: technical" in text
    assert "level is about B1" in text
    assert "clear, simple sentences" in text  # CEFR style
    assert "Stack: python, postgres" in text
    assert "Project: Billing (kafka)" in text
    assert "Never correct the candidate" in text
    assert "repeat" in text


def test_prompt_differs_by_stage_level_and_mode() -> None:
    config = _config()
    assert build_instructions(config, InterviewStage.WRAP_UP) != build_instructions(
        config, InterviewStage.TECHNICAL
    )
    assert "Stage: wrap-up" in build_instructions(config, InterviewStage.WRAP_UP)
    assert "Speak slowly" in build_instructions(_config(language_level="A1"))
    learning = build_instructions(_config(mode=InterviewMode.LEARNING))
    assert "Learning mode" in learning
    assert "Never correct" not in learning


def test_only_wrap_up_may_say_goodbye() -> None:
    config = _config()
    assert "never say goodbye" in build_instructions(config, InterviewStage.SMALL_TALK)
    assert "never say goodbye" in build_instructions(config, InterviewStage.TECHNICAL)
    assert "never say goodbye" not in build_instructions(config, InterviewStage.WRAP_UP)


def test_prompt_without_cv_asks_instead() -> None:
    assert "no CV" in build_instructions(_config())


def test_prompt_includes_question_suggestions() -> None:
    text = build_instructions(_config(), InterviewStage.TECHNICAL, suggestions=["What is MVCC?"])
    assert "What is MVCC?" in text


class Bank:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def suggest(self, **kwargs: Any) -> list[str]:
        self.calls.append(kwargs)
        return ["Explain MVCC"]


async def test_director_asks_the_bank_only_in_the_technical_stage() -> None:
    clock = Clock()
    bank = Bank()
    director = InterviewDirector(_config(), clock=clock, questions=bank)
    director.start()
    assert "Explain MVCC" not in await director.instructions()

    clock.now += stage_starts(30 * 60)[InterviewStage.TECHNICAL] + 1
    assert director.tick() is not None
    director.note_asked("Tell me about indexes.")
    assert "Explain MVCC" in await director.instructions()
    assert bank.calls[0]["asked"] == ["Tell me about indexes."]
    assert bank.calls[0]["scope"] == ["postgres", "system design"]


async def test_technical_prompt_says_how_much_time_is_left() -> None:
    # bb5c9413: with no sense of time the model closed a 10-minute interview at 5 minutes.
    clock = Clock()
    director = InterviewDirector(_config(duration_min=10), clock=clock)
    director.start()
    assert "planned for technical questions" not in await director.instructions()

    starts = stage_starts(10 * 60)
    clock.now += starts[InterviewStage.TECHNICAL] + 1
    assert director.tick() is not None
    assert "About 5 more minutes are planned" in await director.instructions()

    clock.now += starts[InterviewStage.CANDIDATE_QUESTIONS] - starts[InterviewStage.TECHNICAL] - 20
    assert "planned for technical questions" not in await director.instructions()


def test_user_turn_note_only_for_russian() -> None:
    director = InterviewDirector(_config(), clock=Clock())
    assert director.user_turn_note("I used Postgres") is None
    note = director.user_turn_note("Я использовал Postgres")
    assert note is not None
    assert "English" in note
    assert director.user_turn_note("Hello", language="ru") is not None


class ScriptedLLM:
    """Records the prompts it receives and streams a fixed reply in two chunks."""

    def __init__(self) -> None:
        self.calls: list[list[ChatMessage]] = []

    async def stream(self, messages: Sequence[ChatMessage], *, model: str) -> AsyncIterator[str]:
        self.calls.append(list(messages))
        for chunk in ("Hello, ", "tell me more."):
            yield chunk


async def _collect(stream: AsyncIterator[str]) -> str:
    return "".join([d async for d in stream])


async def test_text_interview_runs_stages_and_keeps_history() -> None:
    clock = Clock()
    llm = ScriptedLLM()
    interview = TextInterview(
        InterviewDirector(_config(), clock=clock, profile=PROFILE),
        llm,  # type: ignore[arg-type]
        "m",
    )
    first = interview.begin()
    assert first.to_stage is InterviewStage.SMALL_TALK

    assert await _collect(interview.opening()) == "Hello, tell me more."
    assert "Stage: small talk" in llm.calls[0][0].content

    clock.now += stage_starts(30 * 60)[InterviewStage.EXPERIENCE] + 1
    await _collect(interview.answer("I am fine, thanks."))
    system, *rest = llm.calls[1]
    assert "Stage: experience" in system.content
    assert [m.role for m in rest] == ["assistant", "user"]
    assert [c.to_stage for c in interview.changes] == [
        InterviewStage.SMALL_TALK,
        InterviewStage.EXPERIENCE,
    ]


async def test_text_interview_notes_for_russian_and_requests() -> None:
    llm = ScriptedLLM()
    interview = TextInterview(
        InterviewDirector(_config(), clock=Clock()),
        llm,  # type: ignore[arg-type]
        "m",
    )
    interview.begin()
    await _collect(interview.answer("Я не понимаю"))
    assert llm.calls[0][-1].role == "system"
    assert "continue in English" in llm.calls[0][-1].content

    await _collect(interview.request("repeat"))
    assert "repeat" in llm.calls[1][-1].content.lower()


@pytest.mark.parametrize("minutes", [5, 15, 30, 45, 60])
def test_director_is_over_after_the_duration(minutes: int) -> None:
    clock = Clock()
    director = InterviewDirector(_config(duration_min=minutes), clock=clock)
    director.start()
    assert not director.is_over
    clock.now += minutes * 60
    assert director.is_over
    assert director.remaining_s == 0


@pytest.mark.parametrize("stage", list(InterviewStage))
def test_unclear_speech_on_every_stage(stage: InterviewStage) -> None:
    prompt = build_instructions(_config(), stage)
    assert "assume a speech-recognition error" in prompt
    assert "If the candidate speaks any other language" not in prompt
    if stage is InterviewStage.WRAP_UP:
        assert "answer or acknowledge it" in prompt
        assert "feedback will follow" not in prompt


DIALOGUE = [DialogueTurn("assistant", "How did you test it?")]


def test_repeat_note_names_the_question() -> None:
    director = InterviewDirector(_config(), clock=Clock())
    assert '"How did you test it?"' in director.request_note("repeat", dialogue=DIALOGUE)


def test_repeat_after_interview_questions_does_not_name_an_old_question() -> None:
    clock = Clock()
    director = InterviewDirector(_config(duration_min=15), clock=clock)
    director.start()
    clock.now += 15 * 60 - 1
    while director.tick() is not None:
        pass
    assert director.stage in (InterviewStage.CANDIDATE_QUESTIONS, InterviewStage.WRAP_UP)
    note = director.request_note("repeat", dialogue=DIALOGUE)
    assert "How did you test it?" not in note


def test_director_waits_for_explicit_start_before_advancing_clock() -> None:
    clock = Clock()
    director = InterviewDirector(_config(), clock=clock)
    assert not director.started
    clock.now += 3600
    assert director.tick() is None
    assert not director.is_over
    assert director.remaining_s == 1800
    director.start()
    assert director.started
    assert director.tick() is None
    assert director.remaining_s == 1800


def test_director_proxies_the_pause() -> None:
    clock = Clock()
    director = InterviewDirector(_config(), clock=clock, pause_budget_s=120)
    director.start()
    clock.now += 30
    director.pause()
    assert director.clock_frozen
    clock.now += 60
    director.resume()
    assert director.elapsed_s == pytest.approx(30)
    assert director.paused_total_s == pytest.approx(60)
