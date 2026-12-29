"""Short words for the tests: people who are signed in and send requests."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from types import TracebackType
from typing import Any, Self

from argon2 import PasswordHasher
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Order, Role, Status, User

PASSWORD = "right-password"
_HASH = PasswordHasher().hash(PASSWORD)


def code(response: Response) -> str:
    """The code of a refusal. Checks on the way that the error has the promised shape."""
    body = response.json()
    assert set(body) == {"error"}, body
    assert set(body["error"]) == {"code", "message", "details"}
    return f"{response.status_code} {body['error']['code']}"


class Person:
    def __init__(self, http: AsyncClient, user: User, tokens: dict[str, Any]) -> None:
        self.http, self.id, self.name, self.email = http, user.id, user.name, user.email
        self.tokens = tokens

    async def ask(self, method: str, path: str, **data: Any) -> Response:
        headers = {"Authorization": f"Bearer {self.tokens['access_token']}"}
        return await self.http.request(method, f"/api{path}", headers=headers, json=data or None)

    async def get(self, path: str) -> Response:
        return await self.ask("GET", path)

    async def post(self, path: str, **data: Any) -> Response:
        return await self.ask("POST", path, **data)

    async def put(self, path: str, **data: Any) -> Response:
        return await self.ask("PUT", path, **data)

    async def patch(self, path: str, **data: Any) -> Response:
        return await self.ask("PATCH", path, **data)


class Shop:
    def __init__(self, app: FastAPI) -> None:
        self.app = app
        self.http = self.from_ip("10.0.0.1")

    def from_ip(self, ip: str) -> AsyncClient:
        return AsyncClient(transport=ASGITransport(self.app, client=(ip, 5000)), base_url="http://shop")

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None
    ) -> None:
        await self.http.aclose()

    @asynccontextmanager
    async def db(self) -> AsyncIterator[AsyncSession]:
        async with self.app.state.sessions() as session:
            yield session

    async def login(self, email: str, password: str = PASSWORD, http: AsyncClient | None = None) -> Response:
        return await (http or self.http).post("/api/auth/login", json={"email": email, "password": password})

    async def person(self, name: str, role: Role = Role.CLIENT, *, is_demo: bool = False) -> Person:
        user = User(email=f"{name}@example.com", name=name, role=role, password_hash=_HASH, is_demo=is_demo)
        async with self.db() as db:
            db.add(user)
            await db.commit()
        response = await self.login(user.email)
        return Person(self.http, user, response.json())

    async def order(
        self,
        client: Person,
        manager: Person | None = None,
        status: Status = Status.NEW,
        price: int | None = None,
        device: str = "Phone",
    ) -> int:
        order = Order(
            client_id=client.id,
            manager_id=manager.id if manager else None,
            device=device,
            problem="Broken",
            status=status,
            price=price,
        )
        async with self.db() as db:
            db.add(order)
            await db.commit()
        return order.id
