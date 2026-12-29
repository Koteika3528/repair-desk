"""Start: check the settings, update the database, fill the demo data, serve."""

import asyncio
import logging
import os
import sys
from pathlib import Path

import uvicorn
from alembic import command
from alembic.config import Config

from app import demo
from app.config import ConfigError, Settings, load_settings
from app.db import make_engine, make_sessions
from app.main import create_app
from app.routes.auth import forget_expired

ROOT = Path(__file__).parent.parent
log = logging.getLogger("app")


async def prepare(settings: Settings) -> None:
    engine = make_engine(settings)
    try:
        async with make_sessions(engine)() as db:
            await forget_expired(db)
            if settings.demo_mode:
                await demo.prepare(db)
    finally:
        await engine.dispose()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    try:
        settings = load_settings()
    except ConfigError as error:
        sys.exit(f"The server did not start, check .env:\n{error}")
    command.upgrade(Config(ROOT / "alembic.ini", attributes={"settings": settings}), "head")
    asyncio.run(prepare(settings))
    if settings.demo_mode:
        log.warning("DEMO MODE: the passwords of the demo accounts are shown on the page. Not for real work.")
    host = os.environ.get("HOST", "127.0.0.1")
    uvicorn.run(create_app(settings), host=host, port=8000, server_header=False)


if __name__ == "__main__":
    main()
