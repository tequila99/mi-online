from datetime import datetime
from uuid import UUID

import jwt

from mockint.ports.auth import AuthRejected

ISSUER = "mockint"


class JwtCodec:
    def __init__(self, secret: str) -> None:
        if len(secret.encode()) < 32:
            raise ValueError("AUTH_JWT_SECRET must contain at least 32 bytes")
        self._secret = secret

    def encode(self, kind: str, user: UUID, nonce: UUID, expires: datetime) -> str:
        return jwt.encode(
            {"iss": ISSUER, "aud": kind, "sub": str(user), "jti": str(nonce), "exp": expires},
            self._secret,
            algorithm="HS256",
        )

    def decode(self, token: str, kind: str) -> tuple[UUID, UUID]:
        try:
            claims = jwt.decode(
                token,
                self._secret,
                algorithms=["HS256"],
                audience=kind,
                issuer=ISSUER,
                options={"require": ["sub", "jti", "exp", "iss", "aud"]},
            )
            return UUID(claims["sub"]), UUID(claims["jti"])
        except (jwt.InvalidTokenError, ValueError, TypeError) as exc:
            raise AuthRejected from exc
