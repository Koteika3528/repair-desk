"""Who may do what with an order. The whole table of rights is in this file.

Each check raises the refusal that the client gets. `allowed` runs the same checks to tell the page
which buttons to draw, so the buttons and the server cannot disagree.
"""

from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy import ColumnElement, true

from app.errors import ApiError, forbidden
from app.models import Order, Role, Status, User

FINISHED = {Status.CLOSED, Status.CANCELLED}
NEXT = {
    Status.NEW: {Status.CANCELLED},
    Status.IN_PROGRESS: {Status.READY, Status.CANCELLED},
    Status.READY: {Status.IN_PROGRESS, Status.CLOSED, Status.CANCELLED},
    Status.CLOSED: set[Status](),
    Status.CANCELLED: set[Status](),
}


def visible(user: User) -> ColumnElement[bool]:
    """Goes into every query for orders. For a client, someone else's order does not exist."""
    return Order.client_id == user.id if user.role == Role.CLIENT else true()


def check_take(user: User, order: Order) -> None:
    if user.role != Role.MANAGER:
        raise forbidden("Only a manager takes orders")
    if order.manager_id is not None:
        raise ApiError(409, "already_taken", "This order already has a manager")
    if order.status != Status.NEW:
        raise ApiError(409, "wrong_status", "Only a new order can be taken")


def check_assign(user: User, order: Order) -> None:
    if user.role != Role.ADMIN:
        raise forbidden("Only an administrator assigns managers")
    _check_not_finished(order)


def check_price(user: User, order: Order) -> None:
    _check_in_charge(user, order)
    if order.status != Status.IN_PROGRESS:
        raise ApiError(409, "wrong_status", "The price can be changed only while the order is in progress")


def check_status(user: User, order: Order, status: Status) -> None:
    if user.role == Role.CLIENT:
        if status != Status.CANCELLED:
            raise forbidden("A client can only cancel an order")
        if order.status != Status.NEW:
            raise ApiError(409, "too_late", "The order is already in progress, ask the manager to cancel it")
        return
    _check_in_charge(user, order)
    if status not in NEXT[order.status]:
        raise ApiError(409, "wrong_status", f"An order cannot go from {order.status} to {status}")
    if status == Status.READY and order.price is None:
        raise ApiError(409, "price_needed", "Set the price first")


def check_comment(user: User, order: Order, *, internal: bool) -> None:
    if internal and user.role == Role.CLIENT:
        raise forbidden("Only the staff writes internal notes")
    _check_not_finished(order)


def _check_in_charge(user: User, order: Order) -> None:
    if user.role == Role.ADMIN or (user.role == Role.MANAGER and order.manager_id == user.id):
        return
    if user.role == Role.MANAGER:
        raise ApiError(403, "not_your_order", "Another manager works on this order, or nobody took it yet")
    raise forbidden()


def _check_not_finished(order: Order) -> None:
    if order.status in FINISHED:
        raise ApiError(409, "finished", "The order is finished")


@dataclass(frozen=True, slots=True)
class Allowed:
    take: bool
    assign: bool
    price: bool
    comment: bool
    note: bool
    statuses: list[Status]


def allowed(user: User, order: Order) -> Allowed:
    return Allowed(
        take=_passes(lambda: check_take(user, order)),
        assign=_passes(lambda: check_assign(user, order)),
        price=_passes(lambda: check_price(user, order)),
        comment=_passes(lambda: check_comment(user, order, internal=False)),
        note=_passes(lambda: check_comment(user, order, internal=True)),
        statuses=[status for status in Status if _passes(lambda s=status: check_status(user, order, s))],  # type: ignore[misc]
    )


def _passes(check: Callable[[], None]) -> bool:
    try:
        check()
    except ApiError:
        return False
    return True
