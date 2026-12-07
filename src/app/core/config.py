from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = "postgresql+psycopg://postgres:postgres@localhost:5432/approval"
    # Separate connection for partition drops (maintenance role).
    maintenance_database_url: str | None = None
    debug: bool = False
    auth_key_dir: Path = Path("tmp/auth")
    auth_signing_kid: str = Field(default="current", pattern=r"^[a-zA-Z0-9_-]{1,64}$")
    auth_issuer: str = "approval-workflow"
    auth_audience: str = "approval-workflow-api"
    auth_browser_origin: str | None = None
    auth_access_seconds: int = Field(default=600, gt=0)
    auth_idle_seconds: int = Field(default=86_400, gt=0)
    auth_session_seconds: int = Field(default=604_800, gt=0)
    draft_retention_days: int | None = 30
    default_pending_expiry_days: int | None = 30
    expiry_batch_limit: int = Field(default=500, ge=1)
    payload_max_bytes: int = Field(default=262_144, ge=1)
    history_retention_months: int = Field(default=84, ge=1)
    history_partition_months_ahead: int = Field(default=3, ge=0)
    cars_payload_schema_version: int = Field(default=1, ge=1)
    # Append-only JSON lines of prune runs, outside the database.
    prune_log_path: str = "/var/log/approval/prune.jsonl"
    # Scheduler cadence (crontab expressions for supercronic).
    expiry_sweep_cron: str = "0 * * * *"
    draft_cleanup_cron: str = "15 0 * * *"
    history_partition_cron: str = "0 2 1 * *"
    history_prune_cron: str = "0 3 1 * *"


@lru_cache
def get_settings() -> Settings:
    return Settings()
