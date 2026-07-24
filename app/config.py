"""Application configuration loaded from environment variables."""
from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Synchronous SQLAlchemy URL. Defaults to the docker-compose Postgres service.
    database_url: str = "postgresql+psycopg://settlement:settlement@localhost:5432/settlement"
    app_name: str = "service-export-settlement-ledger"
    # ISO code of the ledger/reporting currency used for the trial balance.
    ledger_currency: str = "USD"


@lru_cache
def get_settings() -> Settings:
    return Settings()
