"""UTC daily allowance. Reservations count until replaced by completed usage."""

from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from math import ceil
from typing import Literal

from mockint.domain.common import StrictModel
from mockint.domain.records import SessionRecord, SessionStatus
from mockint.domain.session import DURATION_GRACE_MIN, DURATION_STEP_MIN

MAX_DAILY_MINUTES = 1440


class TierLimit(StrictModel):
    code: str
    name: str
    daily_minutes: int
    max_session_minutes: int


class UserProfile(StrictModel):
    tier: TierLimit
    language: Literal["ru", "en"] | None = None


class QuotaSnapshot(StrictModel):
    used_today_min: int
    remaining_today_min: int
    allowed_max_min: int
    resets_at: datetime


class QuotaExceeded(ValueError):
    def __init__(self, quota: QuotaSnapshot, requested: int) -> None:
        self.quota, self.requested = quota, requested
        super().__init__("Daily interview quota exceeded")


def day_bounds(now: datetime) -> tuple[datetime, datetime]:
    start = now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    return start, start + timedelta(days=1)


def session_minutes(record: SessionRecord) -> int:
    if record.reserved_at is None:
        return 0
    if record.status in (SessionStatus.CREATED, SessionStatus.ACTIVE):
        return record.config.duration_min
    if record.started_at is None:
        return 0
    # A malformed terminal record must not silently release a reservation.
    if record.ended_at is None:
        return record.config.duration_min
    elapsed = max(0, ceil((record.ended_at - record.started_at).total_seconds() / 60))
    return min(elapsed, record.config.duration_min + DURATION_GRACE_MIN)


def snapshot(limit: TierLimit, sessions: Iterable[SessionRecord], now: datetime) -> QuotaSnapshot:
    start, end = day_bounds(now)
    used = sum(
        session_minutes(s) for s in sessions if s.reserved_at and start <= s.reserved_at < end
    )
    remaining = max(0, limit.daily_minutes - used)
    allowed = min(remaining, limit.max_session_minutes) // DURATION_STEP_MIN * DURATION_STEP_MIN
    return QuotaSnapshot(
        used_today_min=used, remaining_today_min=remaining, allowed_max_min=allowed, resets_at=end
    )


def check_duration(quota: QuotaSnapshot, requested: int) -> None:
    if quota.allowed_max_min < DURATION_STEP_MIN or requested > quota.allowed_max_min:
        raise QuotaExceeded(quota, requested)
