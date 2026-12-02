from typing import Protocol
from uuid import UUID


class NotTelegramAccount(Exception):
    pass


class BotBlocked(Exception):
    pass


class BotUnavailable(Exception):
    pass


class UserNotifier(Protocol):
    async def token_created(self, user_id: UUID, name: str, display_prefix: str) -> None: ...
    async def send_token(self, user_id: UUID, raw: str, name: str) -> None: ...
    async def password_changed(self, user_id: UUID, active_tokens: int) -> None: ...
