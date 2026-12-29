"""Passwords and tokens."""

import asyncio
import hashlib
import hmac
import secrets
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

_hasher = PasswordHasher()  # Argon2id, 64 MiB of memory for one password.
_unknown_user = _hasher.hash(secrets.token_hex(16))
# Hashing is slow on purpose. Four at a time, or a crowd of sign-ins would eat all the memory.
_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="argon2")


async def hash_password(password: str) -> str:
    return await asyncio.get_running_loop().run_in_executor(_pool, _hasher.hash, password)


async def check_password(password: str, password_hash: str | None) -> bool:
    """An unknown address takes as long as a wrong password, so the time does not give it away."""

    def check() -> bool:
        try:
            return _hasher.verify(password_hash or _unknown_user, password)
        except (VerificationError, InvalidHashError):
            return False

    return await asyncio.get_running_loop().run_in_executor(_pool, check) and password_hash is not None


def needs_rehash(password_hash: str) -> bool:
    return _hasher.check_needs_rehash(password_hash)


class AccessTokens:
    """Short signed tokens. They say who came and from which sign-in, but not the role: that is read
    from the database on every request."""

    def __init__(self, secret: str, lifetime: timedelta) -> None:
        self._secret = secret
        self.lifetime = lifetime

    def issue(self, user_id: int, session_id: uuid.UUID) -> str:
        moment = datetime.now(UTC)
        claims = {"sub": str(user_id), "sid": session_id.hex, "iat": moment, "exp": moment + self.lifetime}
        return jwt.encode(claims, self._secret, algorithm="HS256")

    def read(self, token: str) -> tuple[int, uuid.UUID] | None:
        try:
            claims = jwt.decode(
                token, self._secret, algorithms=["HS256"], options={"require": ["exp", "sub", "sid"]}
            )
            return int(claims["sub"]), uuid.UUID(hex=claims["sid"])
        except (jwt.InvalidTokenError, ValueError, TypeError, AttributeError):
            return None


def new_refresh_token(session_id: uuid.UUID) -> tuple[str, str]:
    """The token for the client and its hash for the database."""
    token = f"{session_id.hex}.{secrets.token_urlsafe(32)}"
    return token, digest(token)


def session_of(refresh_token: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(hex=refresh_token.partition(".")[0])
    except ValueError:
        return None


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def same(left: str, right: str) -> bool:
    return hmac.compare_digest(left, right)
