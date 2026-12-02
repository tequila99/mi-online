import json
from collections.abc import Sequence
from html import escape
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from anyio import to_thread

from mockint.ports.notifications import BotBlocked, BotUnavailable


class TelegramBot:
    """Sends via the bot that knows the chat: launch data may come from any configured bot."""

    def __init__(self, tokens: Sequence[str]) -> None:
        self._tokens = [token for token in tokens if token]

    async def send_token(self, chat_id: int, name: str, raw: str) -> None:
        await self.send_message(chat_id, f"Токен MCP «{escape(name)}»\n<code>{raw}</code>", raw)

    async def send_message(self, chat_id: int, text: str, copy: str | None = None) -> None:
        if not self._tokens:
            raise BotUnavailable
        payload = {"chat_id": chat_id, "text": text, "parse_mode": "HTML"}
        if copy is not None:
            payload["reply_markup"] = {
                "inline_keyboard": [[{"text": "Скопировать", "copy_text": {"text": copy}}]]
            }
        data = json.dumps(payload).encode()
        # A user who launched the Mini App via a non-first bot never wrote to the others:
        # those get a 403, so walk the list until some bot can deliver.
        for token in self._tokens:
            request = Request(
                f"https://api.telegram.org/bot{token}/sendMessage",
                data=data,
                headers={"Content-Type": "application/json"},
            )
            try:
                await to_thread.run_sync(self._send, request)
            except BotBlocked:
                continue
            return
        raise BotBlocked

    @staticmethod
    def _send(request: Request) -> None:
        try:
            with urlopen(request, timeout=5) as response:
                if not json.load(response).get("ok"):
                    raise BotUnavailable
        except HTTPError as exc:
            if exc.code == 403:
                raise BotBlocked from None
            raise BotUnavailable from None
        except (URLError, OSError, ValueError):
            raise BotUnavailable from None
