from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = "postgresql+psycopg://postgres:postgres@localhost:5432/approval"
    debug: bool = False
    draft_retention_days: int = 30
    default_pending_expiry_days: int = 30


@lru_cache
def get_settings() -> Settings:
    return Settings()
