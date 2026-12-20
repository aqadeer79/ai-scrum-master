"""Signed tokens with one purpose each. A token for one audience is useless for another."""

from datetime import timedelta
from typing import Any

import jwt
from jwt import InvalidTokenError
from pydantic import SecretStr

from scrum_master.contracts import new_id, utc_now

__all__ = ["InvalidTokenError", "TokenSigner"]

ALGORITHM = "HS256"


class TokenSigner:
    def __init__(self, signing_key: SecretStr, audience: str, lifetime: timedelta) -> None:
        self._key = signing_key.get_secret_value()
        self._audience = audience
        self._lifetime = lifetime

    def issue(self, subject: str, **claims: str) -> str:
        now = utc_now()
        standard = {"sub": subject, "aud": self._audience, "iat": now, "jti": new_id()}
        return jwt.encode(
            claims | standard | {"exp": now + self._lifetime}, self._key, algorithm=ALGORITHM
        )

    def verify(self, token: str) -> dict[str, Any]:
        """Return the claims, or raise `InvalidTokenError`."""
        return jwt.decode(
            token,
            self._key,
            algorithms=[ALGORITHM],
            audience=self._audience,
            options={"require": ["sub", "aud", "iat", "exp"]},
        )
