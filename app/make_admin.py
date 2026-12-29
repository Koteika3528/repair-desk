"""Makes a registered person an administrator: python -m app.make_admin you@example.com"""

import asyncio
import sys

from sqlalchemy import select

from app.config import ConfigError, load_settings
from app.db import make_engine, make_sessions
from app.models import Role, User


async def promote(email: str) -> bool:
    engine = make_engine(load_settings())
    try:
        async with make_sessions(engine)() as db:
            user = await db.scalar(select(User).where(User.email == email.lower()))
            if user is None:
                return False
            user.role, user.is_active = Role.ADMIN, True
            await db.commit()
            return True
    finally:
        await engine.dispose()


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit("Usage: python -m app.make_admin you@example.com")
    try:
        found = asyncio.run(promote(sys.argv[1]))
    except ConfigError as error:
        sys.exit(str(error))
    if not found:
        sys.exit("Nobody is registered with this address. Register on the page first.")
    print("Done, this person is an administrator now.")


if __name__ == "__main__":
    main()
