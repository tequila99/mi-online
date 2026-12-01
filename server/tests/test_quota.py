from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from mockint.domain.quota import (
    QuotaExceeded,
    TierLimit,
    check_duration,
    day_bounds,
    session_minutes,
    snapshot,
)
from mockint.domain.records import SessionRecord, SessionStatus
from mockint.domain.session import SessionConfig

NOW = datetime(2026, 11, 30, 12, tzinfo=UTC)
FREE = TierLimit(code="free", name="Free", daily_minutes=10, max_session_minutes=10)


def record(**changes: object) -> SessionRecord:
    values: dict[str, object] = dict(
        id=uuid4(),
        user_id=uuid4(),
        created_at=NOW,
        reserved_at=NOW,
        config=SessionConfig(
            scope=["python"], tech_level="middle", language_level="B1", duration_min=10
        ).snapshot(),
        status=SessionStatus.COMPLETED,
        started_at=NOW,
        ended_at=NOW + timedelta(seconds=61),
    )
    return SessionRecord.model_validate(values | changes)


@pytest.mark.parametrize(("seconds", "minutes"), [(1, 1), (60, 1), (61, 2), (900, 12), (-1, 0)])
def test_completed_minutes_round_up_and_cap(seconds: int, minutes: int) -> None:
    assert session_minutes(record(ended_at=NOW + timedelta(seconds=seconds))) == minutes


def test_only_reserved_sessions_count() -> None:
    assert session_minutes(record(reserved_at=None)) == 0
    assert session_minutes(record(started_at=None)) == 0
    for status in (SessionStatus.CREATED, SessionStatus.ACTIVE):
        assert session_minutes(record(status=status)) == 10


def test_day_uses_reservation_and_utc_boundaries() -> None:
    start, end = day_bounds(NOW)
    result = snapshot(
        FREE,
        [
            record(reserved_at=start),
            record(reserved_at=start - timedelta(seconds=1)),
            record(reserved_at=end),
            record(reserved_at=end - timedelta(seconds=1)),
        ],
        NOW,
    )
    assert result.used_today_min == 4
    assert result.remaining_today_min == 6
    assert result.allowed_max_min == 5
    assert result.resets_at == end


def test_exhaustion_and_duration_errors() -> None:
    quota = snapshot(FREE, [record(status=SessionStatus.ACTIVE), record()], NOW)
    assert quota.used_today_min == 12
    assert quota.remaining_today_min == quota.allowed_max_min == 0
    with pytest.raises(QuotaExceeded):
        check_duration(quota, 5)
    with pytest.raises(QuotaExceeded):
        check_duration(snapshot(FREE, [], NOW), 15)
    check_duration(snapshot(FREE, [], NOW), 10)


def test_less_than_five_remaining_cannot_start() -> None:
    quota = snapshot(FREE, [record(ended_at=NOW + timedelta(minutes=7))], NOW)
    assert quota.remaining_today_min == 3
    assert quota.allowed_max_min == 0
