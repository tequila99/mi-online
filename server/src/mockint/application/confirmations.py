"""One-use confirmations. A failed consume always requires a new preview."""

import hashlib
import json
import secrets
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel

from mockint.domain.common import StrictModel, utc_now
from mockint.ports.cache import TtlCache

Action = Literal["block_user", "set_user_tier", "update_tier"]


class ConfirmationError(ValueError):
    def __init__(self) -> None:
        super().__init__("Confirmation unavailable or invalid; request a new preview")


class Confirmation(StrictModel):
    actor_id: UUID
    action: Action
    args_hash: str
    snapshot: dict[str, object]
    confirmation_expires_at: AwareDatetime
    block_expires_at: AwareDatetime | None = None


class Ticket(StrictModel):
    confirmation: str
    confirmation_expires_at: AwareDatetime


def args_hash(command: BaseModel) -> str:
    raw = json.dumps(command.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


class ConfirmationService:
    def __init__(
        self, cache: TtlCache, ttl_s: float = 300, clock: Callable[[], datetime] = utc_now
    ) -> None:
        self.cache, self.ttl_s, self.clock = cache, ttl_s, clock

    async def issue(
        self,
        actor_id: UUID,
        action: Action,
        command: BaseModel,
        snapshot: dict[str, object],
        *,
        block_expires_at: datetime | None = None,
    ) -> Ticket:
        token = secrets.token_urlsafe(16)
        expires = self.clock() + timedelta(seconds=self.ttl_s)
        record = Confirmation(
            actor_id=actor_id,
            action=action,
            args_hash=args_hash(command),
            snapshot=snapshot,
            confirmation_expires_at=expires,
            block_expires_at=block_expires_at,
        )
        try:
            await self.cache.set(f"confirm:{token}", record.model_dump_json(), self.ttl_s)
        except Exception:
            raise ConfirmationError from None
        return Ticket(confirmation=token, confirmation_expires_at=expires)

    async def consume(
        self, token: str, actor_id: UUID, action: Action, command: BaseModel
    ) -> Confirmation:
        try:
            raw = await self.cache.pop(f"confirm:{token}")
            record = Confirmation.model_validate_json(raw) if raw is not None else None
        except Exception:
            raise ConfirmationError from None
        if (
            record is None
            or record.actor_id != actor_id
            or record.action != action
            or record.args_hash != args_hash(command)
            or record.confirmation_expires_at <= self.clock()
        ):
            raise ConfirmationError
        return record
