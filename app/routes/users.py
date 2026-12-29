"""People. Only for an administrator."""

from enum import StrEnum
from typing import Annotated

from fastapi import APIRouter, Path, Query
from sqlalchemy import ColumnElement, func, or_, select, update

from app.db import Db
from app.deps import AdminUser
from app.errors import ApiError, forbidden, not_found
from app.models import LoginSession, Role, User, now
from app.routes.orders import Limit, Offset
from app.schemas import MAX_ID, Page, Search, UserOut, UserPatch

router = APIRouter(prefix="/api/users", tags=["Users"])


class UserSort(StrEnum):
    NAME = "name"
    NEWEST = "-created_at"


_SORTS = {UserSort.NAME: (User.name, User.id), UserSort.NEWEST: (User.created_at.desc(), User.id.desc())}


@router.get("")
async def list_users(
    _: AdminUser,
    db: Db,
    role: Role | None = None,
    q: Annotated[Search | None, Query(description="Text in the name or the address")] = None,
    sort: UserSort = UserSort.NAME,
    limit: Limit = 20,
    offset: Offset = 0,
) -> Page[UserOut]:
    where: list[ColumnElement[bool]] = []
    if role:
        where.append(User.role == role)
    if q:
        where.append(or_(User.name.icontains(q, autoescape=True), User.email.icontains(q, autoescape=True)))
    total = await db.scalar(select(func.count()).select_from(User).where(*where)) or 0
    users = await db.scalars(select(User).where(*where).order_by(*_SORTS[sort]).limit(limit).offset(offset))
    return Page(
        items=[UserOut.model_validate(user) for user in users], total=total, limit=limit, offset=offset
    )


@router.patch("/{user_id}")
async def change_user(
    user_id: Annotated[int, Path(ge=1, le=MAX_ID)], data: UserPatch, admin: AdminUser, db: Db
) -> UserOut:
    """A new role works from the next request of that person. A block also closes all their sign-ins.

    Nobody changes their own role or block, so at least one administrator always stays.
    """
    if user_id == admin.id:
        raise ApiError(409, "yourself", "You cannot change your own role or block yourself")
    # Administrators are locked in one order. If two of them block each other at once, the second one
    # is already blocked when the turn comes, and the check below stops them.
    locked = await db.scalars(
        select(User)
        .where(or_(User.role == Role.ADMIN, User.id == user_id))
        .order_by(User.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    people = {person.id: person for person in locked}
    if admin.id not in people or admin.role != Role.ADMIN or not admin.is_active:
        raise forbidden()
    user = people.get(user_id)
    if user is None:
        raise not_found("User")
    if data.role is not None:
        user.role = data.role
    if data.is_active is not None:
        user.is_active = data.is_active
    if data.is_active is False:
        await db.execute(
            update(LoginSession)
            .where(LoginSession.user_id == user.id, LoginSession.revoked_at.is_(None))
            .values(revoked_at=now())
        )
    await db.commit()
    return UserOut.model_validate(user)
