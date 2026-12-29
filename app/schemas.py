"""What the API accepts and returns."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    StringConstraints,
    model_validator,
)

from app.models import EventKind, Order, Role, Status, User
from app.rules import allowed

MAX_ID = 2**31 - 1  # The limit of an integer in PostgreSQL.


def _plain(text: str) -> str:
    if any(ord(char) < 32 and char not in "\n\r\t" for char in text):
        raise ValueError("control characters are not allowed")
    return text


def _one_line(text: str) -> str:
    return " ".join(_plain(text).split())


def _lower(email: str) -> str:
    return email.lower()


Line = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=2, max_length=120), AfterValidator(_one_line)
]
Name = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=2, max_length=80), AfterValidator(_one_line)
]
Text = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000), AfterValidator(_plain)
]
Search = Annotated[str, StringConstraints(strip_whitespace=True, max_length=100), AfterValidator(_plain)]
Email = Annotated[EmailStr, Field(max_length=254), AfterValidator(_lower)]
NewPassword = Annotated[str, Field(min_length=10, max_length=128)]
Id = Annotated[int, Field(ge=1, le=MAX_ID)]
Price = Annotated[int, Field(ge=0, le=100_000_000, description="Whole roubles")]


class In(BaseModel):
    """Unknown fields are an error: `"role": "admin"` in a registration is refused, not ignored."""

    model_config = ConfigDict(extra="forbid")


class RegisterIn(In):
    email: Email
    name: Name
    password: NewPassword


class LoginIn(In):
    email: Annotated[str, Field(max_length=254), AfterValidator(_plain), AfterValidator(_lower)]
    password: Annotated[str, Field(max_length=128)]


class RefreshIn(In):
    refresh_token: Annotated[str, Field(max_length=200)]


class PasswordIn(In):
    old_password: Annotated[str, Field(max_length=128)]
    new_password: NewPassword


class OrderIn(In):
    device: Line
    problem: Text


class AssignIn(In):
    manager_id: Id


class PriceIn(In):
    price: Price


class StatusIn(In):
    status: Status


class CommentIn(In):
    text: Text
    internal: Annotated[bool, Field(description="A note for the staff, the client does not see it")] = False


class UserPatch(In):
    role: Role | None = None
    is_active: bool | None = None

    @model_validator(mode="after")
    def _something(self) -> "UserPatch":
        if self.role is None and self.is_active is None:
            raise ValueError("send role, is_active or both")
        return self


class TokensOut(BaseModel):
    access_token: str
    refresh_token: str
    token_type: Literal["bearer"] = "bearer"  # noqa: S105 - the name of a scheme, not a secret
    expires_in: Annotated[int, Field(description="Seconds until the access token expires")]


class Person(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    email: Annotated[str | None, Field(description="Only the staff sees the address of a client")] = None


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    name: str
    role: Role
    is_active: bool
    is_demo: bool
    created_at: datetime


class AllowedOut(BaseModel):
    """What the caller may do with this order right now."""

    model_config = ConfigDict(from_attributes=True)

    take: bool
    assign: bool
    price: bool
    comment: bool
    note: bool
    statuses: list[Status]


class OrderOut(BaseModel):
    id: int
    device: str
    problem: str
    status: Status
    price: int | None
    client: Person
    manager: Person | None
    created_at: datetime
    updated_at: datetime
    allowed: AllowedOut


class EventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    kind: EventKind
    value: str
    author: str
    author_role: Role
    created_at: datetime


class Page[Item](BaseModel):
    items: list[Item]
    total: int
    limit: int
    offset: int


class DemoAccount(BaseModel):
    role: Role
    name: str
    email: str
    password: str


class ConfigOut(BaseModel):
    demo: bool
    accounts: list[DemoAccount]


def order_out(user: User, order: Order) -> OrderOut:
    staff = user.role != Role.CLIENT
    return OrderOut(
        id=order.id,
        device=order.device,
        problem=order.problem,
        status=order.status,
        price=order.price,
        client=Person(
            id=order.client.id, name=order.client.name, email=order.client.email if staff else None
        ),
        manager=Person(id=order.manager.id, name=order.manager.name) if order.manager else None,
        created_at=order.created_at,
        updated_at=order.updated_at,
        allowed=AllowedOut.model_validate(allowed(user, order)),
    )
