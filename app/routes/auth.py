"""Registration, sign-in, token renewal, sign-out."""

import uuid
from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Query, Request, status
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError

from app import limits
from app.config import Settings
from app.db import Db
from app.deps import CurrentCaller, CurrentUser, check_account, client_ip
from app.errors import ApiError, unauthorized
from app.models import Attempt, LoginSession, User, now
from app.schemas import LoginIn, PasswordIn, RefreshIn, RegisterIn, TokensOut, UserOut
from app.security import (
    AccessTokens,
    check_password,
    hash_password,
    needs_rehash,
    new_refresh_token,
    same,
    session_of,
)
from app.security import digest as hash_token

router = APIRouter(prefix="/api/auth", tags=["Sign-in"])


@router.post("/register", status_code=status.HTTP_201_CREATED)
async def register(data: RegisterIn, request: Request, db: Db) -> TokensOut:
    """A new account is always a client. An administrator raises the role later."""
    await limits.hit(db, f"register|{client_ip(request)}", 10, timedelta(hours=1))
    await db.commit()
    user = User(email=data.email, name=data.name, password_hash=await hash_password(data.password))
    db.add(user)
    try:
        await db.flush()
    except IntegrityError:
        raise ApiError(409, "email_taken", "This address is already registered") from None
    tokens = _open_session(request, db, user)
    await db.commit()
    return tokens


@router.post("/login")
async def login(data: LoginIn, request: Request, db: Db) -> TokensOut:
    """Returns a short access token and a refresh token that works once."""
    settings: Settings = request.app.state.settings
    window = timedelta(minutes=settings.login_window_minutes)
    ip = client_ip(request)
    # The strict limit is for "this address from this IP", so one stranger cannot lock the owner out.
    pair, by_email, by_ip = f"login|{data.email}|{ip}", f"login-email|{data.email}", f"login-ip|{ip}"
    await limits.hit(db, pair, settings.login_attempts, window)
    await limits.hit(db, by_email, settings.login_attempts * 10, window)
    await limits.hit(db, by_ip, settings.login_attempts * 4, window)
    user = await db.scalar(select(User).where(User.email == data.email))
    await db.commit()  # The attempt is saved, and the connection is free while the password is checked.

    if not await check_password(data.password, user.password_hash if user else None) or user is None:
        raise unauthorized("wrong_credentials", "Wrong email or password")
    checked_hash = user.password_hash
    await db.refresh(user)
    if user.password_hash != checked_hash:
        raise unauthorized("wrong_credentials", "Wrong email or password")
    check_account(user, settings)
    if needs_rehash(user.password_hash):
        user.password_hash = await hash_password(data.password)

    await limits.forget(db, pair)
    await limits.forget(db, by_email)
    await limits.give_back(db, by_ip)
    await db.execute(delete(LoginSession).where(LoginSession.expires_at < now()))
    tokens = _open_session(request, db, user)
    await db.commit()
    return tokens


@router.post("/refresh")
async def refresh(data: RefreshIn, request: Request, db: Db) -> TokensOut:
    """Gives a new pair. An old refresh token shown again means a copy was stolen: the sign-in is closed."""
    bad = unauthorized("session_ended", "This sign-in is over, sign in again")
    session_id = session_of(data.refresh_token)
    if session_id is None:
        raise bad
    session = await db.scalar(select(LoginSession).where(LoginSession.id == session_id).with_for_update())
    if session is None or session.revoked_at is not None or session.expires_at <= now():
        raise bad
    if not same(session.refresh_hash, hash_token(data.refresh_token)):
        session.revoked_at = now()
        await db.commit()
        raise unauthorized("token_reused", "This refresh token was already used, sign in again")
    user = await db.get_one(User, session.user_id)
    check_account(user, request.app.state.settings)
    token, session.refresh_hash = new_refresh_token(session.id)
    await db.commit()
    return _tokens(request, session, token)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    caller: CurrentCaller,
    db: Db,
    everywhere: Annotated[bool, Query(description="Close the sign-ins on all devices")] = False,
) -> None:
    """Works at once: the access token stops too, although its time is not over."""
    mine = LoginSession.user_id == caller.user.id if everywhere else LoginSession.id == caller.session.id
    await db.execute(
        update(LoginSession).where(mine, LoginSession.revoked_at.is_(None)).values(revoked_at=now())
    )
    await db.commit()


@router.post("/password", status_code=status.HTTP_204_NO_CONTENT)
async def change_password(data: PasswordIn, caller: CurrentCaller, db: Db) -> None:
    """Closes the sign-ins on all other devices."""
    user = caller.user
    if user.is_demo:
        raise ApiError(403, "demo_account", "The password of a demo account cannot be changed")
    attempts = f"password|{user.id}"
    await limits.hit(db, attempts, 5, timedelta(minutes=15))
    await db.commit()
    if not await check_password(data.old_password, user.password_hash):
        raise ApiError(403, "wrong_password", "The old password is wrong")
    user.password_hash = await hash_password(data.new_password)
    await limits.forget(db, attempts)
    await db.execute(
        update(LoginSession)
        .where(
            LoginSession.user_id == user.id,
            LoginSession.id != caller.session.id,
            LoginSession.revoked_at.is_(None),
        )
        .values(revoked_at=now())
    )
    await db.commit()


@router.get("/me")
async def me(user: CurrentUser) -> UserOut:
    return UserOut.model_validate(user)


async def forget_expired(db: Db) -> None:
    """Housekeeping at the start of the server."""
    await db.execute(delete(LoginSession).where(LoginSession.expires_at < now()))
    await db.execute(delete(Attempt).where(Attempt.resets_at < now()))
    await db.commit()


def _open_session(request: Request, db: Db, user: User) -> TokensOut:
    settings: Settings = request.app.state.settings
    session_id = uuid.uuid4()
    token, token_hash = new_refresh_token(session_id)
    session = LoginSession(
        id=session_id,
        user_id=user.id,
        refresh_hash=token_hash,
        expires_at=now() + timedelta(days=settings.session_days),
    )
    db.add(session)
    return _tokens(request, session, token)


def _tokens(request: Request, session: LoginSession, refresh_token: str) -> TokensOut:
    access: AccessTokens = request.app.state.tokens
    return TokensOut(
        access_token=access.issue(session.user_id, session.id),
        refresh_token=refresh_token,
        expires_in=int(access.lifetime.total_seconds()),
    )
