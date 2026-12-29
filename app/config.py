"""Settings. Everything comes from environment variables, see .env.example."""

from typing import Annotated, Self

from pydantic import Field, SecretStr, ValidationError, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL

DEMO_DB_PASSWORD = "demo-only-password"  # noqa: S105 - refused outside the demo mode, see below


class ConfigError(ValueError):
    """A setting is missing or wrong. The message is meant for the owner of the server."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_ignore_empty=True, extra="ignore")

    demo_mode: bool = False
    secret_key: SecretStr = SecretStr("")

    db_host: str = "localhost"
    db_port: int = 5432
    db_user: str = "desk"
    db_password: SecretStr = SecretStr(DEMO_DB_PASSWORD)
    db_name: str = "desk"

    access_token_minutes: Annotated[int, Field(ge=1, le=60)] = 15
    session_days: Annotated[int, Field(ge=1, le=90)] = 14
    login_attempts: Annotated[int, Field(ge=3, le=100)] = 5
    login_window_minutes: Annotated[int, Field(ge=1, le=1440)] = 15
    max_open_orders: Annotated[int, Field(ge=1, le=1000)] = 20

    @model_validator(mode="after")
    def _no_known_secrets_in_real_work(self) -> Self:
        secret = self.secret_key.get_secret_value()
        if self.demo_mode and not secret:
            return self  # The app makes a random one for each start.
        if len(secret) < 32 or len(set(secret)) < 10:
            raise ValueError("SECRET_KEY: a random string of 32 characters or more is needed")
        if not self.demo_mode and self.db_password.get_secret_value() == DEMO_DB_PASSWORD:
            raise ValueError("POSTGRES_PASSWORD: set your own password, the demo one is public")
        return self

    @property
    def database_url(self) -> URL:
        return URL.create(
            "postgresql+asyncpg",
            username=self.db_user,
            password=self.db_password.get_secret_value(),
            host=self.db_host,
            port=self.db_port,
            database=self.db_name,
        )


def load_settings() -> Settings:
    try:
        return Settings()
    except ValidationError as error:
        # The usual text of this exception repeats the values, and some of them are secrets.
        problems = (
            ".".join(map(str, item["loc"])).upper() + (": " if item["loc"] else "") + item["msg"]
            for item in error.errors(include_input=False, include_url=False)
        )
        raise ConfigError("\n".join(problems).replace("Value error, ", "")) from None
