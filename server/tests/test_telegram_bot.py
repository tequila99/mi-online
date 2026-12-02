import json
from email.message import Message
from io import BytesIO
from typing import Literal
from unittest.mock import patch
from urllib.error import HTTPError

import pytest

from mockint.adapters.telegram_bot import TelegramBot
from mockint.ports.notifications import BotBlocked, BotUnavailable


class _Response:
    def __enter__(self) -> BytesIO:
        return BytesIO(json.dumps({"ok": True}).encode())

    def __exit__(self, *args: object) -> Literal[False]:
        return False


def _forbidden(url: str) -> HTTPError:
    return HTTPError(url, 403, "Forbidden", Message(), None)


async def test_send_falls_back_to_the_bot_that_knows_the_chat() -> None:
    calls: list[str] = []

    def fake_urlopen(request: object, timeout: float) -> _Response:
        url = request.full_url  # type: ignore[attr-defined]
        calls.append(url)
        if "/botAAA/" in url:
            raise _forbidden(url)
        return _Response()

    with patch("mockint.adapters.telegram_bot.urlopen", fake_urlopen):
        await TelegramBot(["AAA", "BBB"]).send_message(1, "hi")

    assert len(calls) == 2
    assert "/botBBB/" in calls[1]


async def test_send_raises_blocked_when_every_bot_gets_403() -> None:
    def fake_urlopen(request: object, timeout: float) -> _Response:
        raise _forbidden(request.full_url)  # type: ignore[attr-defined]

    with (
        patch("mockint.adapters.telegram_bot.urlopen", fake_urlopen),
        pytest.raises(BotBlocked),
    ):
        await TelegramBot(["AAA", "BBB"]).send_message(1, "hi")


async def test_send_without_tokens_is_unavailable() -> None:
    with pytest.raises(BotUnavailable):
        await TelegramBot([]).send_message(1, "hi")
