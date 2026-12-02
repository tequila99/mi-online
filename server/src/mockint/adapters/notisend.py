import logging

import httpx2

from mockint.ports.auth import AuthUnavailable

logger = logging.getLogger(__name__)


class NotiSendMailer:
    def __init__(self, mail_key: str, sender: str) -> None:
        self._mail_key = mail_key
        self._sender = sender

    async def send(self, email: str, subject: str, html: str, text: str) -> None:
        try:
            async with httpx2.AsyncClient(timeout=10) as client:
                response = await client.post(
                    "https://api.notisend.ru/v1/email/messages",
                    headers={"Authorization": f"Bearer {self._mail_key}"},
                    json={
                        "from_email": self._sender,
                        "from_name": "Mock Interviews",
                        "to": email,
                        "subject": subject,
                        "html": html,
                        "text": text,
                    },
                )
                response.raise_for_status()
        except httpx2.HTTPStatusError as exc:
            logger.warning("NotiSend returned HTTP %s", exc.response.status_code)
            raise AuthUnavailable from exc
        except httpx2.HTTPError as exc:
            logger.warning("NotiSend request failed (%s)", type(exc).__name__)
            raise AuthUnavailable from exc
