"""Alembic uses the same settings as the server."""

import asyncio

from alembic import context
from sqlalchemy import Connection, text

from app.config import load_settings
from app.db import make_engine
from app.models import Base


def migrate(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=Base.metadata, compare_type=True)
    with context.begin_transaction():
        # If several servers start at once, the first one migrates and the rest wait.
        connection.execute(text("SET LOCAL lock_timeout = '60s'"))
        connection.execute(text("SET LOCAL statement_timeout = '10min'"))
        connection.execute(text("SELECT pg_advisory_xact_lock(720431)"))
        context.run_migrations()


async def main() -> None:
    engine = make_engine(context.config.attributes.get("settings") or load_settings())
    async with engine.connect() as connection:
        await connection.run_sync(migrate)
    await engine.dispose()


asyncio.run(main())
