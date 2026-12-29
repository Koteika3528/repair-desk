"""Settings, migrations, demo data and the start of the server."""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import func, select, update

from app import demo
from app.config import DEMO_DB_PASSWORD, ConfigError, Settings, load_settings
from app.main import create_app
from app.make_admin import promote
from app.models import Event, Order, Role, User
from tests.people import Person, Shop, code

GOOD = "a1b2c3d4e5f6a7b8c9d0a1b2c3d4e5f6"


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> pytest.MonkeyPatch:
    monkeypatch.chdir(tmp_path)  # Away from the .env of a developer.
    for name in ("DEMO_MODE", "SECRET_KEY", "DB_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


@pytest.mark.parametrize(
    ("values", "problem"),
    [
        ({}, "SECRET_KEY"),
        ({"SECRET_KEY": "short"}, "SECRET_KEY"),
        ({"SECRET_KEY": "x" * 64}, "SECRET_KEY"),
        ({"SECRET_KEY": GOOD}, "POSTGRES_PASSWORD"),
        ({"SECRET_KEY": GOOD, "DB_PASSWORD": DEMO_DB_PASSWORD}, "POSTGRES_PASSWORD"),
        ({"SECRET_KEY": GOOD, "DB_PASSWORD": "own", "SESSION_DAYS": "0"}, "SESSION_DAYS"),
        ({"DEMO_MODE": "true", "SECRET_KEY": "short"}, "SECRET_KEY"),
    ],
)
def test_server_refuses_known_and_weak_secrets(
    env: pytest.MonkeyPatch, values: dict[str, str], problem: str
) -> None:
    for name, value in values.items():
        env.setenv(name, value)
    with pytest.raises(ConfigError) as error:
        load_settings()
    assert problem in str(error.value)
    assert GOOD not in str(error.value)


def test_good_settings(env: pytest.MonkeyPatch) -> None:
    env.setenv("SECRET_KEY", GOOD)
    env.setenv("DB_PASSWORD", "p@ss/word#1")
    settings = load_settings()
    assert not settings.demo_mode
    assert settings.database_url.password == "p@ss/word#1"
    assert GOOD not in repr(settings)


def test_process_stops_with_a_clear_message(tmp_path: Path) -> None:
    env = {name: value for name, value in os.environ.items() if name not in {"DEMO_MODE", "SECRET_KEY"}}
    env["PYTHONPATH"] = str(Path(__file__).parent.parent)
    done = subprocess.run(
        [sys.executable, "-m", "app"], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=30
    )
    assert done.returncode == 1
    assert "SECRET_KEY" in done.stderr
    assert "Traceback" not in done.stderr


def test_migrations_match_the_models(database: None, alembic: Config) -> None:
    command.check(alembic)


def test_migrations_go_down_and_up(database: None, alembic: Config) -> None:
    command.downgrade(alembic, "base")
    command.upgrade(alembic, "head")


async def test_demo_data_can_be_changed_and_restored(shop: Shop, settings: Settings) -> None:
    app = create_app(settings.model_copy(update={"demo_mode": True}))
    try:
        async with Shop(app) as open_day:
            async with open_day.db() as db:
                await demo.prepare(db)
            config = (await open_day.http.get("/api/demo")).json()
            assert [account["role"] for account in config["accounts"]] == ["client", "manager", "admin"]
            people = {}
            for account in config["accounts"]:
                tokens = await open_day.login(account["email"], account["password"])
                user = User(id=0, name=account["name"], email=account["email"])
                people[account["role"]] = Person(open_day.http, user, tokens.json())
            change = await people["client"].post("/auth/password", old_password="x", new_password="x" * 10)
            assert code(change) == "403 demo_account"

            async with open_day.db() as db:
                await db.execute(update(User).where(User.role != Role.ADMIN).values(is_active=False))
                await db.commit()
                await demo.prepare(db)  # The next start gives the access back and adds no second set.
                assert await db.scalar(select(func.count()).select_from(User).where(User.is_active)) == 5
                assert await db.scalar(select(func.count()).select_from(Order)) == len(demo.ORDERS)

            assert code(await people["manager"].post("/demo/reset")) == "403 forbidden"
            await people["client"].post("/orders", device="Phone", problem="Broken")
            assert (await people["admin"].post("/demo/reset")).status_code == 204
            async with open_day.db() as db:
                assert await db.scalar(select(func.count()).select_from(Order)) == len(demo.ORDERS)
                assert await db.scalar(select(func.min(Order.id))) == 1
                assert (await db.scalar(select(func.count()).select_from(Event)) or 0) > 10
    finally:
        await app.state.engine.dispose()


async def test_ordinary_mode_has_no_demo_accounts(shop: Shop) -> None:
    assert (await shop.http.get("/api/demo")).json() == {"demo": False, "accounts": []}


async def test_first_administrator(shop: Shop, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    anna = await shop.person("anna")
    monkeypatch.setattr("app.make_admin.load_settings", lambda: settings)
    assert not await promote("nobody@example.com")
    assert await promote("Anna@Example.com")
    assert (await anna.get("/users")).status_code == 200
