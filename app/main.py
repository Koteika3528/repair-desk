"""Puts the application together."""

import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from app import demo, errors
from app.config import Settings, load_settings
from app.db import Db, make_engine, make_sessions
from app.routes import auth, orders, users
from app.security import AccessTokens
from app.shell import Shell

WEB = Path(__file__).parent / "web"

ABOUT = """
Orders of a repair shop: a client creates them, a manager works on them, an administrator runs everything.

**How to try it here:** send `POST /api/auth/login`, copy `access_token` from the answer, press **Authorize**
and paste it. The [main page](/) does the same with buttons.

Every error has one shape: `{"error": {"code": "...", "message": "...", "details": []}}`.
"""

_REFUSALS: dict[int | str, dict[str, object]] = {
    401: {"model": errors.ErrorOut, "description": "No sign-in, or it is over"},
    403: {"model": errors.ErrorOut, "description": "The role or the owner does not allow it"},
    409: {"model": errors.ErrorOut, "description": "The current state does not allow it"},
    422: {"model": errors.ErrorOut, "description": "Wrong data"},
    429: {"model": errors.ErrorOut, "description": "Too many attempts"},
}


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()
    engine = make_engine(settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        await engine.dispose()

    app = FastAPI(
        title="Repair desk API",
        version="1.0.0",
        description=ABOUT,
        lifespan=lifespan,
        redoc_url=None,
        responses=_REFUSALS,
    )
    app.state.settings = settings
    app.state.engine = engine
    app.state.sessions = make_sessions(engine)
    app.state.tokens = AccessTokens(
        settings.secret_key.get_secret_value() or secrets.token_hex(32),
        timedelta(minutes=settings.access_token_minutes),
    )
    app.add_middleware(Shell)
    errors.install(app)
    for router in (auth.router, orders.router, users.router, demo.router):
        app.include_router(router)

    @app.get("/health/live", include_in_schema=False)
    async def live() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/health/ready", include_in_schema=False)
    async def ready(db: Db) -> dict[str, str]:
        await db.execute(text("SELECT 1"))
        return {"status": "ok"}

    @app.get("/", include_in_schema=False)
    async def page() -> FileResponse:
        return FileResponse(WEB / "index.html")

    app.mount("/static", StaticFiles(directory=WEB), name="static")
    return app
