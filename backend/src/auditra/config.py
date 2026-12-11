"""Deterministic configuration loading for the Auditra AI backend and Alembic."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]
ENV_FILE_PATH = BACKEND_DIR / ".env"


class Settings(BaseSettings):
    """Application settings loaded from process environment and `backend/.env`."""

    model_config = SettingsConfigDict(
        env_prefix="AUDITRA_",
        env_file=ENV_FILE_PATH,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    environment: Literal["development", "test", "production"] = "development"
    app_name: str = "Auditra AI API"
    app_version: str = "0.1.0"
    database_url: str = Field(
        default="postgresql+psycopg://auditra:auditra_dev_password@localhost:5432/auditra_dev"
    )
    cors_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:3000", "http://127.0.0.1:3000"]
    )
    db_connect_timeout_seconds: int = Field(default=3, ge=1, le=30)
    db_check_timeout_ms: int = Field(default=2000, ge=250, le=10000)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached settings instance."""
    return Settings()
