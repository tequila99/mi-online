"""Normalized administrative commands shared by previews, hashes and writes."""

from datetime import UTC, datetime
from typing import Annotated, Self
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BeforeValidator,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from mockint.domain.common import StrictModel


def _optional_text(value: object) -> object:
    return value.strip() or None if isinstance(value, str) else value


OptionalNote = Annotated[
    Annotated[str, Field(max_length=500)] | None, BeforeValidator(_optional_text)
]
TierCode = Annotated[str, Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9_.-]+$")]


class Command(StrictModel):
    model_config = ConfigDict(str_strip_whitespace=True)


class BlockUser(Command):
    user_id: UUID
    duration_days: Annotated[int, Field(strict=True, ge=1, le=3650)] | None = None
    until: AwareDatetime | None = None
    internal_note: str = Field(min_length=1, max_length=1000)
    public_reason: OptionalNote = None

    @field_validator("until")
    @classmethod
    def utc_seconds(cls, value: datetime | None) -> datetime | None:
        return value.astimezone(UTC).replace(microsecond=0) if value else None

    @model_validator(mode="after")
    def exclusive_duration(self) -> Self:
        if self.duration_days is not None and self.until is not None:
            raise ValueError("Specify duration_days or until, not both")
        return self


class SetUserTier(Command):
    user_id: UUID
    tier_code: TierCode


class UnblockUser(Command):
    user_id: UUID
    note: OptionalNote = None


class UpdateTier(Command):
    code: TierCode
    daily_minutes: Annotated[int, Field(strict=True)] | None = None
    max_session_minutes: Annotated[int, Field(strict=True)] | None = None

    @model_validator(mode="after")
    def nonempty_patch(self) -> Self:
        if self.daily_minutes is None and self.max_session_minutes is None:
            raise ValueError("Specify at least one tier limit")
        return self
