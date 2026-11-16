from pathlib import Path
from uuid import UUID

from scripts.latency_report import collect, report

from mockint.application.interviewer import build_instructions
from mockint.application.session_naming import (
    config_from_metadata,
    room_name,
    session_id_from_room,
)
from mockint.config import Settings
from mockint.domain.session import SessionConfig

FALLBACK = Settings(_env_file=None).dev_session_config
SESSION = UUID("5f1d2c3b-0000-4000-8000-0000000000aa")


def test_room_name_round_trip() -> None:
    assert session_id_from_room(room_name(SESSION)) == SESSION
    assert session_id_from_room("playground-xyz") != SESSION
    assert session_id_from_room("session-not-a-uuid").version == 4


def test_config_from_metadata() -> None:
    meta = SessionConfig(
        scope=["kafka"], tech_level="middle", language_level="B1", duration_min=30
    ).model_dump_json()
    assert config_from_metadata(meta, fallback_json=FALLBACK).scope == ["kafka"]
    assert config_from_metadata(None, fallback_json=FALLBACK).duration_min == 15
    assert config_from_metadata("{bad", fallback_json=FALLBACK).duration_min == 15


def test_instructions_mention_scope_and_level() -> None:
    config = SessionConfig.model_validate_json(FALLBACK)
    text = build_instructions(config)
    for part in ("postgres", "B2", "senior"):
        assert part in text


def _turn_line(seq: int, length_ms: int, start_ms: int = 0) -> str:
    return (
        f'{{"id":"00000000-0000-4000-9000-{seq:012d}","session_id":"{SESSION}","seq":{seq},'
        f'"ts":"2026-11-16T10:00:00Z","offset_ms":0,"type":"user_turn",'
        f'"payload":{{"text":"answer","language":"en","started_ms":{start_ms},'
        f'"ended_ms":{start_ms + length_ms}}}}}'
    )


def _agent_line(seq: int) -> str:
    return (
        f'{{"id":"00000000-0000-4000-a000-{seq:012d}","session_id":"{SESSION}","seq":{seq},'
        f'"ts":"2026-11-16T10:00:00Z","offset_ms":0,"type":"agent_turn",'
        f'"payload":{{"text":"next question"}}}}'
    )


def _metrics_line(seq: int, total: float) -> str:
    return (
        f'{{"id":"00000000-0000-4000-8000-{seq:012d}","session_id":"{SESSION}","seq":{seq},'
        f'"ts":"2026-11-16T10:00:00Z","offset_ms":0,"type":"metrics",'
        f'"payload":{{"total_ms":{total},"llm_ttft_ms":300}}}}'
    )


def test_latency_report_gate(tmp_path: Path) -> None:
    path = tmp_path / "events.jsonl"
    lines = [_metrics_line(0, 9_999)]  # greeting, skipped
    lines += [_metrics_line(i, 1000 + i) for i in range(1, 22)]
    path.write_text("\n".join(lines) + "\n")
    text, passed = report(collect([path]))
    assert not passed
    assert "0/5 long answers" in text

    # two turns with no reply in between are one answer: 20 s + 15 s counts as long
    lines += [_turn_line(200, 20_000), _turn_line(201, 15_000, 21_000), _agent_line(202)]
    for i in range(4):
        lines += [_turn_line(100 + 2 * i, 31_000), _agent_line(101 + 2 * i)]
    path.write_text("\n".join(lines) + "\n")
    text, passed = report(collect([path]))
    assert passed
    assert "PASS" in text
    assert "total_ms" in text

    path.write_text("\n".join(lines[:5]) + "\n")
    text, passed = report(collect([path]))
    assert not passed
    assert "INCONCLUSIVE" in text
