from datetime import UTC, datetime
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from mockint.adapters.notifier import AccountNotifier
from mockint.adapters.notisend import NotiSendMailer
from mockint.adapters.postgres.repositories import PostgresUserRepository
from mockint.adapters.postgres.tables import AuthAccountRow, TelegramIdentityRow
from mockint.adapters.telegram_bot import TelegramBot


@pytest.mark.parametrize(
    ("telegram", "verified", "language", "tg_language", "english"),
    [
        (True, True, "en", "ru", True),
        (True, False, None, "en-US", True),
        (False, True, "ru", None, False),
        (True, True, None, "de", False),
    ],
)
@pytest.mark.parametrize("failed_channel", ["none", "telegram", "mail"])
async def test_block_delivery_channels(
    engine: AsyncEngine,
    telegram: bool,
    verified: bool,
    language: str | None,
    tg_language: str | None,
    english: bool,
    failed_channel: str,
) -> None:
    db = async_sessionmaker(engine)
    user = uuid4()
    users = PostgresUserRepository(db)
    await users.ensure(user)
    if language:
        await users.set_language(user, language)
    async with db.begin() as conn:
        conn.add(
            AuthAccountRow(
                email="user@example.com",
                user_id=user,
                password_hash="x",
                verification_id=None if verified else uuid4(),
            )
        )
        if telegram:
            conn.add(TelegramIdentityRow(user_id=user, telegram_id=123, language_code=tg_language))
    mailer, bot = AsyncMock(spec=NotiSendMailer), AsyncMock(spec=TelegramBot)
    if failed_channel == "telegram":
        bot.send_message.side_effect = RuntimeError("failed")
    if failed_channel == "mail":
        mailer.send.side_effect = RuntimeError("failed")
    notifier = AccountNotifier(db, mailer, bot, "https://example.com/settings")
    await notifier.account_blocked(user, datetime(2027, 1, 1, tzinfo=UTC), "<reason & text>")
    assert bot.send_message.await_count == int(telegram)
    assert mailer.send.await_count == int(verified)
    if telegram:
        text = bot.send_message.call_args.args[1]
        assert "&lt;reason &amp; text&gt;" in text
        assert ("Until:" in text) == english
    if verified:
        html, plain = mailer.send.call_args.args[2:]
        assert "&lt;reason &amp; text&gt;" in html
        assert "<reason & text>" in plain
        assert ("Until:" in plain) == english
        assert ("Settings" if english else "Настройки") in html
