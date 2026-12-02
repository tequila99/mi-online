import json
from html import escape
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from anyio import to_thread

from mockint.ports.notifications import BotBlocked, BotUnavailable


class TelegramBot:
    def __init__(self, token: str) -> None:
        self._token = token

    async def send_token(self, chat_id: int, name: str, raw: str) -> None:
        await self.send_message(chat_id, f"Токен MCP «{escape(name)}»\n<code>{raw}</code>", raw)

    async def send_message(self, chat_id: int, text: str, copy: str | None = None) -> None:
        if not self._token:
            raise BotUnavailable
        payload = {"chat_id": chat_id, "text": text, "parse_mode": "HTML"}
        if copy is not None:
            payload["reply_markup"] = {
                "inline_keyboard": [[{"text": "Скопировать", "copy_text": {"text": copy}}]]
            }
        request = Request(
            f"https://api.telegram.org/bot{self._token}/sendMessage",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
        )
        await to_thread.run_sync(self._send, request)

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
