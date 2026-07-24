from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    database_url: str = "postgresql+psycopg://settlement:settlement@localhost:5432/settlement"
    auto_migrate: bool = False
    seed_on_start: bool = False
    app_name: str = "service-export-settlement-ledger"

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")


@lru_cache
def get_settings() -> Settings:
    return Settings()
