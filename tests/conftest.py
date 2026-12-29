"""The tests run on a real PostgreSQL, in a database of their own that they create and clean."""

import asyncio
import os
from collections.abc import AsyncIterator
from pathlib import Path

import asyncpg
import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from sqlalchemy import text

from app.config import Settings
from app.main import create_app
from tests.people import Shop

ROOT = Path(__file__).parent.parent
TEST_DB = os.environ.get("DB_NAME", "desk") + "_test"  # Never the working database.


@pytest.fixture(scope="session")
def settings() -> Settings:
    with_demo = Settings(
        _env_file=None,  # type: ignore[call-arg]
        demo_mode=True,
        secret_key="0123456789abcdef-only-for-the-tests",  # type: ignore[arg-type]
        db_name=TEST_DB,
    )
    # The password of the test database may be the public one, so the check of settings is passed by here.
    return with_demo.model_copy(update={"demo_mode": False})


@pytest.fixture(scope="session")
def alembic(settings: Settings) -> Config:
    return Config(ROOT / "alembic.ini", attributes={"settings": settings})


@pytest.fixture(scope="session")
def database(settings: Settings, alembic: Config) -> None:
    async def create() -> None:
        connection = await asyncpg.connect(
            host=settings.db_host,
            port=settings.db_port,
            user=settings.db_user,
            password=settings.db_password.get_secret_value(),
            database="postgres",
        )
        if not await connection.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", TEST_DB):
            await connection.execute(f'CREATE DATABASE "{TEST_DB}"')
        await connection.close()

    asyncio.run(create())
    command.upgrade(alembic, "head")


@pytest.fixture
async def app(settings: Settings, database: None) -> AsyncIterator[FastAPI]:
    app = create_app(settings)
    async with app.state.engine.begin() as connection:
        await connection.execute(
            text("TRUNCATE users, login_sessions, attempts, orders, events RESTART IDENTITY CASCADE")
        )
    yield app
    await app.state.engine.dispose()


@pytest.fixture
async def shop(app: FastAPI) -> AsyncIterator[Shop]:
    async with Shop(app) as shop:
        yield shop
