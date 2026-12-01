"""Verify Telegram launch data without I/O or trusting client identity fields."""

import hashlib
import hmac
import json
from urllib.parse import parse_qsl

from mockint.ports.auth import TelegramLaunch


class InitDataRejected(ValueError):
    def __init__(self, message: str, reason: str = "format") -> None:
        super().__init__(message)
        self.reason = reason


def verify_init_data(
    raw: str, bot_tokens: list[str], *, now: float, max_age_s: int
) -> TelegramLaunch:
    reason = "format"
    try:
        if len(raw.encode()) > 4096:
            raise ValueError()
        pairs = parse_qsl(raw, keep_blank_values=True, strict_parsing=True, errors="strict")
        data = dict(pairs)
        if len(data) != len(pairs):
            raise ValueError()
        given = data.pop("hash")
        check = "\n".join(f"{key}={value}" for key, value in sorted(data.items())).encode()
        matched = None
        for index, token in enumerate(bot_tokens):
            secret = hmac.digest(b"WebAppData", token.encode(), "sha256")
            expected = hmac.new(secret, check, hashlib.sha256).hexdigest()
            if hmac.compare_digest(expected, given):
                matched = index
        reason = "signature"
        if matched is None:
            raise ValueError()
        reason = "format"
        date = int(data["auth_date"])
        reason = "age"
        if date < now - max_age_s or date > now + 60:
            raise ValueError()
        reason = "format"
        user = json.loads(data["user"])
        if not isinstance(user, dict):
            raise ValueError()
        uid = user["id"]
        if type(uid) is not int or not 0 < uid <= 9223372036854775807:
            raise ValueError()
        for key, limit in (("username", 32), ("language_code", 35)):
            value = user.get(key)
            if value is not None and (not isinstance(value, str) or len(value) > limit):
                raise ValueError()
        # Display only: an unusually long or malformed name must not block the sign-in.
        first_name = user.get("first_name")
        display_name = first_name[:64] if isinstance(first_name, str) else None
        return TelegramLaunch(
            uid,
            user.get("username"),
            user.get("language_code"),
            date,
            matched,
            display_name,
        )
    except (ValueError, KeyError, TypeError, UnicodeError) as exc:
        raise InitDataRejected("Invalid Telegram launch data", reason) from exc
