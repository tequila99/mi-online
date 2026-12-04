from datetime import datetime
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, Field


class UserBlock(BaseModel):
    id: UUID
    user_id: UUID
    created_at: AwareDatetime
    created_by: UUID | None
    expires_at: AwareDatetime | None
    internal_note: str = Field(max_length=1000)
    public_reason: str | None = Field(max_length=500)
    lifted_at: AwareDatetime | None = None
    lifted_by: UUID | None = None
    lift_note: str | None = Field(default=None, max_length=500)


def is_active(block: UserBlock, now: datetime) -> bool:
    return block.lifted_at is None and (block.expires_at is None or block.expires_at > now)


class UserBlockedError(Exception):
    def __init__(self, public_reason: str | None, expires_at: datetime | None) -> None:
        super().__init__("User is blocked")
        self.public_reason, self.expires_at = public_reason, expires_at


class AlreadyBlockedError(ValueError):
    pass


class BlockSnapshot(BaseModel):
    latest_block_id: UUID | None
