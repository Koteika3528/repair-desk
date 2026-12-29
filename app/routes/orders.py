"""Repair orders. The rights are in app/rules.py, here they are only asked."""

from datetime import timedelta
from enum import StrEnum
from typing import Annotated

from fastapi import APIRouter, Path, Query, Request, status
from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.orm import joinedload

from app import limits, rules
from app.db import Db
from app.deps import ClientUser, CurrentUser
from app.errors import ApiError, not_found
from app.models import Event, EventKind, Order, Role, Status, User, now
from app.schemas import (
    MAX_ID,
    AssignIn,
    CommentIn,
    EventOut,
    OrderIn,
    OrderOut,
    Page,
    PriceIn,
    Search,
    StatusIn,
    order_out,
)

router = APIRouter(prefix="/api/orders", tags=["Orders"])

OrderId = Annotated[int, Path(ge=1, le=MAX_ID)]
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0, le=100_000)]


class Scope(StrEnum):
    ALL = "all"
    MINE = "mine"
    FREE = "free"


class OrderSort(StrEnum):
    NEWEST = "-created_at"
    OLDEST = "created_at"
    CHANGED = "-updated_at"
    CHEAP = "price"
    EXPENSIVE = "-price"


_SORTS = {
    OrderSort.NEWEST: (Order.created_at.desc(), Order.id.desc()),
    OrderSort.OLDEST: (Order.created_at, Order.id),
    OrderSort.CHANGED: (Order.updated_at.desc(), Order.id.desc()),
    OrderSort.CHEAP: (Order.price.asc().nulls_last(), Order.id),
    OrderSort.EXPENSIVE: (Order.price.desc().nulls_last(), Order.id.desc()),
}


@router.get("")
async def list_orders(
    user: CurrentUser,
    db: Db,
    status: Status | None = None,
    scope: Annotated[
        Scope, Query(description="mine: the caller is the client or the manager; free: no manager")
    ] = (Scope.ALL),
    q: Annotated[Search | None, Query(description="Text in the device or the problem")] = None,
    sort: OrderSort = OrderSort.NEWEST,
    limit: Limit = 20,
    offset: Offset = 0,
) -> Page[OrderOut]:
    """A client gets only their own orders, whatever the filters say."""
    where: list[ColumnElement[bool]] = [rules.visible(user)]
    if status:
        where.append(Order.status == status)
    if scope == Scope.MINE:
        where.append((Order.client_id if user.role == Role.CLIENT else Order.manager_id) == user.id)
    if scope == Scope.FREE:
        where.append(Order.manager_id.is_(None))
    if q:
        where.append(
            or_(Order.device.icontains(q, autoescape=True), Order.problem.icontains(q, autoescape=True))
        )
    total = await db.scalar(select(func.count()).select_from(Order).where(*where)) or 0
    orders = await db.scalars(
        select(Order).where(*where).options(*_PEOPLE).order_by(*_SORTS[sort]).limit(limit).offset(offset)
    )
    return Page(items=[order_out(user, order) for order in orders], total=total, limit=limit, offset=offset)


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_order(data: OrderIn, user: ClientUser, request: Request, db: Db) -> OrderOut:
    """Only a client creates orders, and always for themselves."""
    await limits.hit(db, f"order|{user.id}", 30, timedelta(hours=1))
    await limits.open_orders(db, user, request.app.state.settings.max_open_orders)
    order = Order(client_id=user.id, client=user, manager=None, device=data.device, problem=data.problem)
    db.add(order)
    await db.flush()
    _record(db, order, user, EventKind.CREATED)
    await db.commit()
    return order_out(user, order)


@router.get("/{order_id}")
async def get_order(order_id: OrderId, user: CurrentUser, db: Db) -> OrderOut:
    """Someone else's order looks to a client exactly like one that does not exist: 404."""
    return order_out(user, await _find(db, user, order_id))


@router.post("/{order_id}/take")
async def take_order(order_id: OrderId, user: CurrentUser, db: Db) -> OrderOut:
    """A manager takes a free order. If two press at once, one gets it and the other gets 409."""
    order = await _find(db, user, order_id, lock=True)
    rules.check_take(user, order)
    order.manager_id, order.manager = user.id, user
    order.status = Status.IN_PROGRESS
    return await _save(db, order, user, EventKind.TAKEN)


@router.post("/{order_id}/assign")
async def assign_order(order_id: OrderId, data: AssignIn, user: CurrentUser, db: Db) -> OrderOut:
    """An administrator gives the order to any active manager."""
    order = await _find(db, user, order_id, lock=True)
    rules.check_assign(user, order)
    # The lock keeps this person a manager until the order is saved.
    manager = await db.scalar(select(User).where(User.id == data.manager_id).with_for_update(read=True))
    if manager is None or manager.role != Role.MANAGER or not manager.is_active:
        raise ApiError(409, "not_a_manager", "This user is not an active manager")
    if order.manager_id == manager.id:
        raise ApiError(409, "already_taken", "This manager already has the order")
    order.manager_id, order.manager = manager.id, manager
    if order.status == Status.NEW:
        order.status = Status.IN_PROGRESS
    return await _save(db, order, user, EventKind.ASSIGNED, manager.name)


@router.put("/{order_id}/price")
async def set_price(order_id: OrderId, data: PriceIn, user: CurrentUser, db: Db) -> OrderOut:
    order = await _find(db, user, order_id, lock=True)
    rules.check_price(user, order)
    order.price = data.price
    return await _save(db, order, user, EventKind.PRICE, str(data.price))


@router.post("/{order_id}/status")
async def change_status(order_id: OrderId, data: StatusIn, user: CurrentUser, db: Db) -> OrderOut:
    """new → in_progress → ready → closed, or cancelled. The order row is locked while the step is checked."""
    order = await _find(db, user, order_id, lock=True)
    rules.check_status(user, order, data.status)
    order.status = data.status
    return await _save(db, order, user, EventKind.STATUS, data.status.value)


@router.get("/{order_id}/events")
async def list_events(
    order_id: OrderId, user: CurrentUser, db: Db, limit: Limit = 50, offset: Offset = 0
) -> Page[EventOut]:
    """Changes and comments, newest first. Internal notes are not in the answer for a client."""
    order = await _find(db, user, order_id)
    where = [Event.order_id == order.id]
    if user.role == Role.CLIENT:
        where.append(Event.kind != EventKind.NOTE)
    total = await db.scalar(select(func.count()).select_from(Event).where(*where)) or 0
    events = await db.scalars(
        select(Event)
        .where(*where)
        .options(joinedload(Event.actor))
        .order_by(Event.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return Page(items=[_event_out(event) for event in events], total=total, limit=limit, offset=offset)


@router.post("/{order_id}/comments", status_code=status.HTTP_201_CREATED)
async def add_comment(order_id: OrderId, data: CommentIn, user: CurrentUser, db: Db) -> EventOut:
    await limits.hit(db, f"comment|{user.id}", 100, timedelta(hours=1))
    order = await _find(db, user, order_id, lock=True)
    rules.check_comment(user, order, internal=data.internal)
    event = _record(db, order, user, EventKind.NOTE if data.internal else EventKind.COMMENT, data.text)
    order.updated_at = now()
    await db.commit()
    return _event_out(event)


_PEOPLE = (joinedload(Order.client), joinedload(Order.manager))


async def _find(db: Db, user: User, order_id: int, *, lock: bool = False) -> Order:
    query = select(Order).where(Order.id == order_id, rules.visible(user)).options(*_PEOPLE)
    order = await db.scalar(query.with_for_update(of=Order) if lock else query)
    if order is None:
        raise not_found("Order")
    return order


async def _save(db: Db, order: Order, user: User, kind: EventKind, value: str = "") -> OrderOut:
    order.updated_at = now()
    _record(db, order, user, kind, value)
    await db.commit()
    return order_out(user, order)


def _record(db: Db, order: Order, user: User, kind: EventKind, value: str = "") -> Event:
    event = Event(order_id=order.id, actor_id=user.id, actor=user, kind=kind, value=value)
    db.add(event)
    return event


def _event_out(event: Event) -> EventOut:
    return EventOut(
        id=event.id,
        kind=event.kind,
        value=event.value,
        author=event.actor.name,
        author_role=event.actor.role,
        created_at=event.created_at,
    )
