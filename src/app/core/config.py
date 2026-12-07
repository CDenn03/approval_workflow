from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = "postgresql+psycopg://postgres:postgres@localhost:5432/approval"
    debug: bool = False
    draft_retention_days: int | None = 30
    default_pending_expiry_days: int | None = 30
    expiry_batch_limit: int = Field(default=500, ge=1)
    payload_max_bytes: int = Field(default=262_144, ge=1)
    history_retention_months: int = Field(default=84, ge=1)
    history_partition_months_ahead: int = Field(default=3, ge=0)
    cars_payload_schema_version: int = Field(default=1, ge=1)


@lru_cache
def get_settings() -> Settings:
    return Settings()
