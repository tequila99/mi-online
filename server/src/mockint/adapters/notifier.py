import logging
from datetime import UTC, datetime
from html import escape
from uuid import UUID

from sqlalchemy import select

from mockint.adapters.notisend import NotiSendMailer
from mockint.adapters.postgres.repositories import Factory
from mockint.adapters.postgres.tables import AuthAccountRow, TelegramIdentityRow, UserRow
from mockint.adapters.telegram_bot import TelegramBot
from mockint.ports.notifications import NotTelegramAccount


class AccountNotifier:
    def __init__(self, db: Factory, mailer: NotiSendMailer, bot: TelegramBot, settings_url: str):
        self.db = db
        self.mailer = mailer
        self.bot = bot
        self.settings_url = settings_url

    async def _chat(self, user_id: UUID) -> int | None:
        async with self.db() as db:
            return await db.scalar(
                select(TelegramIdentityRow.telegram_id).where(
                    TelegramIdentityRow.user_id == user_id
                )
            )

    async def _mail(self, user_id: UUID, subject: str, text: str) -> None:
        async with self.db() as db:
            email = await db.scalar(
                select(AuthAccountRow.email).where(
                    AuthAccountRow.user_id == user_id, AuthAccountRow.verification_id.is_(None)
                )
            )
        if email:
            await self._send_mail(email, subject, text)

    async def _send_mail(
        self, email: str, subject: str, text: str, settings_label: str = "Настройки"
    ) -> None:
        await self.mailer.send(
            email,
            subject,
            f'<p>{escape(text)}</p><a href="{escape(self.settings_url)}">{settings_label}</a>',
            f"{text}\n{self.settings_url}",
        )

    async def send_token(self, user_id: UUID, raw: str, name: str) -> None:
        chat = await self._chat(user_id)
        if chat is None:
            raise NotTelegramAccount
        await self.bot.send_token(chat, name, raw)

    async def token_created(self, user_id: UUID, name: str, display_prefix: str) -> None:
        text = f"Создан токен MCP «{name}» ({display_prefix})."
        chat = await self._chat(user_id)
        if chat is not None:
            await self.bot.send_message(chat, escape(text))
        else:
            await self._mail(user_id, "Создан токен MCP", text)

    async def password_changed(self, user_id: UUID, active_tokens: int) -> None:
        text = "Пароль изменён."
        if active_tokens:
            text += f" Активных токенов MCP: {active_tokens}. Проверьте их в настройках."
        await self._mail(user_id, "Пароль изменён", text)

    async def account_blocked(
        self, user_id: UUID, expires_at: datetime | None, public_reason: str | None
    ) -> None:
        async with self.db() as db:
            recipient = (
                await db.execute(
                    select(
                        UserRow.language,
                        TelegramIdentityRow.telegram_id,
                        TelegramIdentityRow.language_code,
                        AuthAccountRow.email,
                    )
                    .select_from(UserRow)
                    .outerjoin(TelegramIdentityRow, TelegramIdentityRow.user_id == UserRow.id)
                    .outerjoin(
                        AuthAccountRow,
                        (AuthAccountRow.user_id == UserRow.id)
                        & AuthAccountRow.verification_id.is_(None),
                    )
                    .where(UserRow.id == user_id)
                )
            ).one_or_none()
        if recipient is None:
            return
        language, chat, telegram_language, email = recipient
        language = language or telegram_language or "ru"
        english = language.lower().split("-")[0] == "en"
        subject = "New interviews are restricted" if english else "Новые интервью недоступны"
        text = (
            "You cannot create or start new interviews. Current interviews can continue."
            if english
            else (
                "Вы не можете создавать и запускать новые интервью. "
                "Текущее интервью можно продолжить."
            )
        )
        text += (" Until: " if english else " До: ") + (
            expires_at.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")
            if expires_at
            else ("indefinitely" if english else "бессрочно")
        )
        if public_reason:
            text += (" Reason: " if english else " Причина: ") + public_reason
        if chat is not None:
            try:
                await self.bot.send_message(chat, escape(text))
            except Exception:
                logging.getLogger(__name__).warning("block_telegram_failed user_id=%s", user_id)
        if email:
            try:
                await self._send_mail(email, subject, text, "Settings" if english else "Настройки")
            except Exception:
                logging.getLogger(__name__).warning("block_email_failed user_id=%s", user_id)
