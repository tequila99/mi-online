from scripts.latency_report import early_entries

from mockint.domain.events import AgentTurnEvent, UserTurnEvent
from tests.test_evaluation import fixture_events


def test_early_entry_uses_speech_boundaries() -> None:
    events = fixture_events()
    user = next(event for event in events if isinstance(event, UserTurnEvent))
    agent = next(event for event in events if isinstance(event, AgentTurnEvent))
    previous = user.model_copy(
        update={"payload": user.payload.model_copy(update={"speech_ended_ms": 1000})}
    )
    reply = agent.model_copy(
        update={
            "payload": agent.payload.model_copy(update={"started_ms": 2500, "interrupted": True})
        }
    )
    resumed = user.model_copy(
        update={"payload": user.payload.model_copy(update={"speech_started_ms": 3999})}
    )
    assert early_entries([previous, reply, resumed]) == (1, 1)
    resumed = resumed.model_copy(
        update={"payload": resumed.payload.model_copy(update={"speech_started_ms": 4000})}
    )
    assert early_entries([previous, reply, resumed]) == (0, 1)
    assert early_entries([previous, reply, user]) == (0, 0)
