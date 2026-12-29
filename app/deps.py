"""Who is asking. The role, the block and the sign-out are read from the database on every request."""

from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from ipaddress import ip_address, ip_network
from typing import Annotated, Any

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select

from app.config import Settings
from app.db import Db
from app.errors import ApiError, forbidden, unauthorized
from app.models import LoginSession, Role, User, now

_bearer = HTTPBearer(auto_error=False, description="The access_token from POST /api/auth/login")


@dataclass(frozen=True, slots=True)
class Caller:
    user: User
    session: LoginSession


async def _caller(
    request: Request, db: Db, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]
) -> Caller:
    if credentials is None:
        raise unauthorized()
    ids = request.app.state.tokens.read(credentials.credentials)
    if ids is None:
        raise unauthorized("token_expired", "The access token is wrong or expired")
    user_id, session_id = ids
    found = (
        await db.execute(
            select(User, LoginSession)
            .join(LoginSession, LoginSession.user_id == User.id)
            .where(User.id == user_id, LoginSession.id == session_id)
        )
    ).one_or_none()
    if found is None:
        raise unauthorized("session_ended", "This sign-in is over, sign in again")
    user, session = found
    check_account(user, request.app.state.settings)
    if session.revoked_at is not None or session.expires_at <= now():
        raise unauthorized("session_ended", "This sign-in is over, sign in again")
    return Caller(user, session)


def check_account(user: User, settings: Settings) -> None:
    if not user.is_active:
        raise ApiError(403, "account_blocked", "The account is blocked, contact the administrator")
    if user.is_demo and not settings.demo_mode:
        raise ApiError(403, "demo_is_off", "Demo accounts work only in the demo mode")


CurrentCaller = Annotated[Caller, Depends(_caller)]


async def _user(caller: CurrentCaller) -> User:
    return caller.user


CurrentUser = Annotated[User, Depends(_user)]


def _only(role: Role) -> Callable[[User], Coroutine[Any, Any, User]]:
    async def check(user: CurrentUser) -> User:
        if user.role != role:
            raise forbidden()
        return user

    return check


ClientUser = Annotated[User, Depends(_only(Role.CLIENT))]
AdminUser = Annotated[User, Depends(_only(Role.ADMIN))]


def client_ip(request: Request) -> str:
    """For limits. One IPv6 customer owns a whole /64 network, so it counts as one address."""
    host = request.client.host if request.client else ""
    try:
        address = ip_address(host)
    except ValueError:
        return "unknown"
    return str(ip_network((address, 64), strict=False)) if address.version == 6 else host
