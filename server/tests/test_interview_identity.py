from unittest.mock import AsyncMock

from mockint.application.interview_assistant import InterviewAssistant
from mockint.application.interviewer import build_instructions
from mockint.domain.session import FictionalRole, InterviewerVoice, SessionConfig
from tests.test_director import _config


async def test_repeated_llm_company_gets_replaced_and_identity_is_frozen() -> None:
    llm = AsyncMock()
    # A model may repeat both the company and an unsuitable interviewer name.
    llm.complete.return_value = FictionalRole(
        position="Backend Engineer",
        company="NebulaStream Data Systems",
        interviewer_name="Emma",
    )
    assistant = InterviewAssistant(llm, "fake")
    recent: list[FictionalRole] = []
    companies, names = [], []
    for _ in range(4):
        named = await assistant.name(
            _config(interviewer_voice=InterviewerVoice.TROY), recent=recent
        )
        assert named.scenario is not None
        assert named.scenario.interviewer_name != "Emma"
        assert named.title == f"{named.scenario.company} · Backend Engineer"
        companies.append(named.scenario.company)
        names.append(named.scenario.interviewer_name)
        restored = SessionConfig.model_validate(named.snapshot().model_dump())
        assert restored.scenario == named.scenario
        assert f'"{named.scenario.interviewer_name}"' in build_instructions(restored)
        recent.insert(0, named.scenario)
    assert len(set(companies)) == 4
    assert len(set(names)) == 4


async def test_manual_title_and_explicit_persona_are_preserved() -> None:
    llm = AsyncMock()
    scenario = FictionalRole(
        position="Engineer", company="Custom Studio", interviewer_name="Morgan"
    )
    named = await InterviewAssistant(llm, "fake").name(
        _config(title="My interview", scenario=scenario)
    )
    assert named.title == "My interview"
    assert named.scenario == scenario
    llm.complete.assert_not_awaited()


async def test_fallback_varies_and_legacy_snapshots_remain_readable() -> None:
    assistant = InterviewAssistant(None, "fake")
    first = await assistant.name(_config(interviewer_voice=InterviewerVoice.HANNAH))
    assert first.scenario is not None
    second = await assistant.name(
        _config(interviewer_voice=InterviewerVoice.HANNAH), recent=[first.scenario]
    )
    assert second.scenario is not None
    assert first.scenario.company != second.scenario.company
    assert first.scenario.interviewer_name != second.scenario.interviewer_name
    assert first.scenario.interviewer_name in ("Maya", "Nora", "Emma", "Sophie", "Clara", "Julia")
    old = _config(scenario={"company": "Old Company", "position": "Engineer"})
    assert old.scenario is not None
    assert old.scenario.interviewer_name is None
    assert '"Alex"' in build_instructions(old)


def test_retired_grok_voices_in_stored_configs_are_forgotten() -> None:
    legacy = _config(interviewer_voice="american_female")
    assert legacy.interviewer_voice is None
    assert _config(interviewer_voice="daniel").interviewer_voice is InterviewerVoice.DANIEL
