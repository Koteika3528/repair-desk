"""Wrong and hostile requests: one shape of errors, nothing about the inside of the server."""

from collections.abc import AsyncIterator

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pytest import LogCaptureFixture
from sqlalchemy import text

from app.config import Settings
from app.db import Db
from app.main import create_app
from app.models import Role
from tests.people import Shop, code


async def test_wrong_address_and_method(shop: Shop) -> None:
    assert code(await shop.http.get("/api/nothing")) == "404 not_found"
    assert code(await shop.http.delete("/api/orders")) == "405 method_not_allowed"


async def test_refused_password_is_not_repeated(shop: Shop) -> None:
    data = {"email": "not an address", "name": "Some one", "password": "short-pw"}
    response = await shop.http.post("/api/auth/register", json=data)
    assert code(response) == "422 invalid_data"
    assert "short-pw" not in response.text
    assert {item["field"] for item in response.json()["error"]["details"]} == {"email", "password"}


@pytest.mark.parametrize(
    "body",
    [
        b"",
        b"{",
        b"[]",
        b"null",
        b'"text"',
        b"\xff\xfe",
        b"[" * 60_000,
        b'{"device": "a\\u0000b", "problem": "x"}',
        b'{"device": "\\ud800 lone", "problem": "x"}',
        b'{"device": 5, "problem": ["x"]}',
        b'{"device": "   ", "problem": "x"}',
        b'{"device": "Phone", "problem": "x", "client_id": 1, "status": "closed"}',
    ],
)
async def test_broken_bodies(shop: Shop, body: bytes) -> None:
    anna = await shop.person("anna")
    headers = {"Authorization": f"Bearer {anna.tokens['access_token']}", "Content-Type": "application/json"}
    response = await shop.http.post("/api/orders", content=body, headers=headers)
    assert code(response) in {"422 invalid_data", "400 bad_request"}


async def test_strange_values_in_login_and_search(shop: Shop) -> None:
    anna = await shop.person("anna")
    for email in ("\x00", "'; --", "a" * 254):
        assert (await shop.login(email, "\x00")).status_code in {401, 422}
    assert code(await anna.get("/orders?q=%00")) == "422 invalid_data"


async def test_numbers_beyond_the_database(shop: Shop) -> None:
    irina = await shop.person("irina", Role.ADMIN)
    for number in ("0", "-1", "2147483648", "99999999999999999999", "one"):
        assert code(await irina.get(f"/orders/{number}")) == "422 invalid_data"
        assert code(await irina.patch(f"/users/{number}", role="client")) == "422 invalid_data"


async def test_large_bodies_are_refused(shop: Shop) -> None:
    async def parts() -> AsyncIterator[bytes]:
        for _ in range(100):
            yield b"a" * 1024

    headers = {"Content-Type": "application/json"}
    declared = await shop.http.post("/api/auth/login", content=b"a" * 100_000, headers=headers)
    in_parts = await shop.http.post("/api/auth/login", content=parts(), headers=headers)
    assert code(declared) == code(in_parts) == "413 too_large"


async def test_unexpected_error_hides_its_reason(app: FastAPI, caplog: LogCaptureFixture) -> None:
    @app.get("/api/broken")
    async def broken() -> None:
        raise RuntimeError("password of the database is 12345")

    async with AsyncClient(transport=ASGITransport(app), base_url="http://shop") as http:
        response = await http.get("/api/broken")
    assert code(response) == "500 server_error"
    assert "12345" not in response.text
    assert response.headers["X-Request-ID"] in response.text  # The same number is in the log.
    assert response.headers["X-Request-ID"] in caplog.text


@pytest.mark.parametrize(("state", "answer"), [("40P01", "503 try_later"), ("42703", "500 server_error")])
async def test_database_errors(shop: Shop, state: str, answer: str) -> None:
    """A deadlock passes by itself, so try again. A mistake in a query does not."""

    @shop.app.get("/api/broken")
    async def broken(db: Db) -> None:
        await db.execute(text(f"DO $$ BEGIN RAISE EXCEPTION 'inside' USING ERRCODE = '{state}'; END $$"))

    response = await shop.http.get("/api/broken")
    assert code(response) == answer
    assert "inside" not in response.text


async def test_database_is_away(settings: Settings) -> None:
    app = create_app(settings.model_copy(update={"db_port": 1}))
    async with AsyncClient(transport=ASGITransport(app), base_url="http://shop") as http:
        assert (await http.get("/health/live")).status_code == 200
        response = await http.get("/health/ready")
        assert code(response) == "503 try_later"
        assert response.headers["Retry-After"]


async def test_headers_of_the_page_and_the_api(shop: Shop) -> None:
    page = await shop.http.get("/")
    assert "script-src 'self';" in page.headers["Content-Security-Policy"]
    assert "frame-ancestors 'none'" in page.headers["Content-Security-Policy"]
    assert "http" not in page.text.replace("http-equiv", "")  # Nothing is loaded from other sites.
    for name in ("app.js", "api.js", "texts.js", "style.css", "icon.svg"):
        file = await shop.http.get(f"/static/{name}")
        assert (file.status_code, file.headers["X-Content-Type-Options"]) == (200, "nosniff")
    api = await shop.http.get("/api/demo")
    assert api.headers["Cache-Control"] == "no-store"
    assert (await shop.http.get("/static/../config.py")).status_code == 404
    assert (await shop.http.get("/static/%2e%2e/config.py")).status_code == 404
