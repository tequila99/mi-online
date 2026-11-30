import hashlib
import hmac
import json
from urllib.parse import urlencode

import pytest

from mockint.application.telegram_init_data import InitDataRejected, verify_init_data

BOT = "test-bot-token"
NOW = 1800000000


def signed(**changes: str) -> str:
    fields = {
        "auth_date": str(NOW),
        "user": json.dumps({"id": 42, "username": "Alice", "language_code": "ru"}),
        "signature": "third-party-signature",
    }
    fields.update(changes)
    check = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    secret = hmac.digest(b"WebAppData", BOT.encode(), "sha256")
    fields["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(fields)


def test_signature_and_second_bot() -> None:
    launch = verify_init_data(signed(), ["other", BOT], now=NOW, max_age_s=86400)
    assert launch.telegram_id == 42
    assert launch.bot_index == 1


@pytest.mark.parametrize(
    ("first_name", "expected"), [("Ann", "Ann"), ("x" * 80, "x" * 64), (7, None)]
)
def test_first_name_is_display_only(first_name: object, expected: str | None) -> None:
    user = json.dumps({"id": 42, "first_name": first_name})
    launch = verify_init_data(signed(user=user), [BOT], now=NOW, max_age_s=86400)
    assert launch.display_name == expected


@pytest.mark.parametrize(
    "raw",
    [
        signed() + "&auth_date=1",
        signed().replace("Alice", "Mallory"),
        signed(auth_date=str(NOW - 86401)),
        signed(auth_date=str(NOW + 61)),
        signed(user="{}"),
        signed(user="[]"),
        signed(user="null"),
        signed(user='{"id":true}'),
        signed(user='{"id":-1}'),
        signed(user='{"id":42,"username":3}'),
        signed() + "x" * 4096,
        "bad",
        "auth_date=1&user={}",
    ],
)
def test_rejected(raw: str) -> None:
    with pytest.raises(InitDataRejected):
        verify_init_data(raw, [BOT], now=NOW, max_age_s=86400)


def test_wrong_bot() -> None:
    with pytest.raises(InitDataRejected):
        verify_init_data(signed(), ["other"], now=NOW, max_age_s=86400)
