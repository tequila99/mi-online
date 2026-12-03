"""Opaque keyset cursors, bound to the listing and filters that issued them.

The filters are kept as a short hash only, so a cursor never carries search text.
"""

import base64
import hashlib
import json
from collections.abc import Callable, Sequence
from datetime import datetime
from uuid import UUID

from mockint.ports.repositories import Keyset

_MAX_LENGTH = 256


class InvalidCursorError(ValueError):
    def __init__(self) -> None:
        super().__init__("Invalid cursor")


def _scope(scope: Sequence[object]) -> str:
    raw = json.dumps([None if part is None else str(part) for part in scope])
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def encode_cursor(keyset: Keyset, *scope: object) -> str:
    at, row_id = keyset
    raw = f"{at.isoformat()}|{row_id}|{_scope(scope)}"
    return base64.urlsafe_b64encode(raw.encode()).decode()


def decode_cursor(cursor: str | None, *scope: object) -> Keyset | None:
    if cursor is None:
        return None
    try:
        if len(cursor) > _MAX_LENGTH:
            raise ValueError
        at, row_id, fingerprint = (
            base64.urlsafe_b64decode(cursor.encode("ascii")).decode().split("|")
        )
        keyset = datetime.fromisoformat(at), UUID(row_id)
    except ValueError:  # UnicodeError and binascii.Error are ValueErrors too
        raise InvalidCursorError from None
    if fingerprint != _scope(scope) or keyset[0].utcoffset() is None:
        raise InvalidCursorError
    return keyset


def page[T](
    rows: list[T], limit: int, keyset: Callable[[T], Keyset], *scope: object
) -> tuple[list[T], str | None]:
    """Split a ``limit + 1`` fetch into the page and the cursor of its last row."""
    if len(rows) <= limit:
        return rows, None
    return rows[:limit], encode_cursor(keyset(rows[limit - 1]), *scope)
