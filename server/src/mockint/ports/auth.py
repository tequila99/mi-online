from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

ACCESS_TTL = 15 * 60
REFRESH_TTL = 30 * 24 * 60 * 60


class AuthRejected(Exception):
    pass


class EmailUnconfirmed(Exception):
    pass


class UnknownEmail(Exception):
    pass


class AuthUnavailable(Exception):
    pass


class EmailNotAllowed(Exception):
    pass


class AuthService(Protocol):
    origin: str
    secure_cookies: bool

    async def register(self, email: str, password: str) -> None: ...
    async def confirm(self, token: str) -> None: ...
    async def request_reset(self, email: str) -> None: ...
    async def reset_password(self, token: str, password: str) -> UUID: ...
    async def login(self, email: str, password: str) -> tuple[str, str]: ...
    async def open_session(self, user_id: UUID) -> tuple[str, str]: ...
    async def refresh(self, token: str) -> tuple[str, str]: ...
    async def logout(self, token: str) -> None: ...
    async def authenticate(self, token: str) -> UUID: ...
    async def confirmed_email(self, user: UUID) -> str | None:
        """The email of a confirmed account, or ``None`` for an unknown or unconfirmed one."""
        ...


@dataclass(frozen=True, slots=True)
class TelegramLaunch:
    telegram_id: int
    username: str | None
    language_code: str | None
    auth_date: int
    bot_index: int
    display_name: str | None = None


class TelegramRegistrationClosed(Exception):
    pass


class TelegramNotAllowed(Exception):
    pass


class TelegramAuthService(Protocol):
    async def login(self, launch: TelegramLaunch) -> tuple[str, UUID]:
        """An access JWT backed by a fresh ``auth_session`` and the linked user id."""
        ...


class TicketRejected(Exception):
    pass


class LoginTicketService(Protocol):
    async def issue(self, user_id: UUID, return_to: str) -> str: ...
    async def peek(self, token: str) -> str | None: ...
    async def redeem(self, token: str) -> tuple[UUID, str]: ...
