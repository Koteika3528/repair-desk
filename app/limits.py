"""Limits on repeated actions. The counters are in PostgreSQL, so several processes share them."""

from datetime import timedelta

from sqlalchemy import case, delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import ApiError
from app.models import Attempt, Order, User, now
from app.security import digest


async def hit(db: AsyncSession, name: str, limit: int, window: timedelta) -> None:
    """Counts first and compares after, in one statement: a burst of parallel requests is counted too."""
    moment = now()
    expired = Attempt.resets_at <= moment
    statement = insert(Attempt).values(key=digest(name), count=1, resets_at=moment + window)
    count, resets_at = (
        await db.execute(
            statement.on_conflict_do_update(
                index_elements=[Attempt.key],
                set_={
                    "count": case((expired, 1), else_=Attempt.count + 1),
                    "resets_at": case((expired, moment + window), else_=Attempt.resets_at),
                },
            ).returning(Attempt.count, Attempt.resets_at)
        )
    ).one()
    if count > limit:
        seconds = max(1, int((resets_at - moment).total_seconds()))
        await db.commit()
        raise ApiError(
            429, "too_many_attempts", "Too many attempts, try again later", {"Retry-After": str(seconds)}
        )


async def forget(db: AsyncSession, name: str) -> None:
    await db.execute(delete(Attempt).where(Attempt.key == digest(name)))


async def give_back(db: AsyncSession, name: str) -> None:
    await db.execute(
        update(Attempt).where(Attempt.key == digest(name), Attempt.count > 0).values(count=Attempt.count - 1)
    )


async def open_orders(db: AsyncSession, client: User, most: int) -> None:
    """Call it after `hit` in the same transaction: `hit` makes parallel requests of one person wait."""
    count = await db.scalar(
        select(func.count())
        .select_from(Order)
        .where(Order.client_id == client.id, Order.status.not_in(["closed", "cancelled"]))
    )
    if (count or 0) >= most:
        raise ApiError(409, "too_many_orders", f"You already have {most} open orders")
