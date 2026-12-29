"""Invented people and orders for the demo mode, and the button that brings them back."""

from datetime import timedelta

from fastapi import APIRouter, Request
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import Db
from app.deps import AdminUser
from app.errors import not_found
from app.models import Event, EventKind, Order, Role, Status, User, now
from app.schemas import ConfigOut, DemoAccount
from app.security import hash_password

DEMO_PASSWORD = "demo-password"  # noqa: S105 - shown on the page, the accounts work only in the demo mode

ANNA, PAVEL, OLEG, MARINA, IRINA = 1, 2, 3, 4, 5
PEOPLE = [
    (ANNA, "anna@example.com", "Анна", Role.CLIENT),
    (PAVEL, "pavel@example.com", "Павел", Role.CLIENT),
    (OLEG, "oleg@example.com", "Олег", Role.MANAGER),
    (MARINA, "marina@example.com", "Марина", Role.MANAGER),
    (IRINA, "irina@example.com", "Ирина", Role.ADMIN),
]
ON_THE_PAGE = (ANNA, OLEG, IRINA)

# client, manager, device, problem, status, price, hours ago, [(who, kind, value)]
ORDERS: list[tuple[int, int | None, str, str, Status, int | None, int, list[tuple[int, EventKind, str]]]] = [
    (
        PAVEL,
        MARINA,
        "Стиральная машина",
        "Не сливает воду, на экране ошибка E20.",
        Status.IN_PROGRESS,
        4200,
        74,
        [
            (MARINA, EventKind.TAKEN, ""),
            (MARINA, EventKind.PRICE, "4200"),
            (MARINA, EventKind.NOTE, "Насос под замену, заказан."),
        ],
    ),
    (
        ANNA,
        OLEG,
        "Ноутбук",
        "Сильно греется и выключается через полчаса работы.",
        Status.READY,
        3500,
        50,
        [
            (OLEG, EventKind.TAKEN, ""),
            (OLEG, EventKind.NOTE, "Внутри следы жидкости, предупредить при выдаче."),
            (OLEG, EventKind.PRICE, "3500"),
            (ANNA, EventKind.COMMENT, "Цена подходит, делайте."),
            (OLEG, EventKind.STATUS, "ready"),
        ],
    ),
    (
        ANNA,
        MARINA,
        "Кофемашина",
        "Течёт снизу, кофе идёт еле-еле.",
        Status.IN_PROGRESS,
        None,
        27,
        [(MARINA, EventKind.TAKEN, ""), (MARINA, EventKind.COMMENT, "Разобрали, цену скажем завтра.")],
    ),
    (PAVEL, None, "Телефон", "Разбит экран, сенсор работает.", Status.NEW, None, 5, []),
    (ANNA, None, "Робот-пылесос", "Ездит по кругу и не находит базу.", Status.NEW, None, 2, []),
]

router = APIRouter(prefix="/api/demo", tags=["Demo"])


@router.get("")
async def demo_config(request: Request) -> ConfigOut:
    """Tells the page whether to show the demo accounts."""
    if not request.app.state.settings.demo_mode:
        return ConfigOut(demo=False, accounts=[])
    return ConfigOut(
        demo=True,
        accounts=[
            DemoAccount(role=role, name=name, email=email, password=DEMO_PASSWORD)
            for number, email, name, role in PEOPLE
            if number in ON_THE_PAGE
        ],
    )


@router.post("/reset", status_code=204)
async def reset_demo(_: AdminUser, request: Request, db: Db) -> None:
    """Deletes everything and creates the demo data again. Exists only in the demo mode."""
    if not request.app.state.settings.demo_mode:
        raise not_found("Page")
    password_hash = await hash_password(DEMO_PASSWORD)
    await db.execute(
        text("TRUNCATE users, login_sessions, attempts, orders, events RESTART IDENTITY CASCADE")
    )
    db.expunge_all()
    await _fill(db, password_hash)
    await db.commit()


async def prepare(db: AsyncSession) -> None:
    """First start: fills an empty database. Next ones: give the demo people their roles and access back."""
    password_hash = await hash_password(DEMO_PASSWORD)
    await db.execute(text("LOCK TABLE users IN SHARE ROW EXCLUSIVE MODE"))  # Two servers may start at once.
    if await db.scalar(select(User.id).limit(1)) is None:
        await _fill(db, password_hash)
    else:
        roles = {email: role for _, email, _, role in PEOPLE}
        for user in await db.scalars(select(User).where(User.is_demo)):
            user.role, user.is_active, user.password_hash = roles[user.email], True, password_hash
    await db.commit()


async def _fill(db: AsyncSession, password_hash: str) -> None:
    people = {}
    for number, email, name, role in PEOPLE:
        people[number] = User(email=email, name=name, role=role, password_hash=password_hash, is_demo=True)
        db.add(people[number])
        await db.flush()  # One by one, so that the numbers go in this order.
    for client, manager, device, problem, status, price, hours, history in ORDERS:
        created = now() - timedelta(hours=hours)
        updated = created + timedelta(minutes=20 * len(history))
        order = Order(
            client_id=people[client].id,
            manager_id=people[manager].id if manager else None,
            device=device,
            problem=problem,
            status=status,
            price=price,
            created_at=created,
            updated_at=updated,
        )
        db.add(order)
        await db.flush()
        for step, (who, kind, value) in enumerate([(client, EventKind.CREATED, ""), *history]):
            moment = created + timedelta(minutes=20 * step)
            db.add(
                Event(order_id=order.id, actor_id=people[who].id, kind=kind, value=value, created_at=moment)
            )
            await db.flush()
