"""Deterministic configuration loading for the Auditra AI backend, worker, and Alembic."""

from functools import lru_cache
import json
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]
ENV_FILE_PATH = BACKEND_DIR / ".env"
DEFAULT_DEV_SESSION_SECRET = "dev-insecure-session-secret-change-in-prod"


def _parse_origin_list(value: object) -> object:
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return []
        if stripped.startswith("["):
            parsed = json.loads(stripped)
            if isinstance(parsed, list):
                return [str(item).strip().rstrip("/") for item in parsed if str(item).strip()]
        return [item.strip().rstrip("/") for item in stripped.split(",") if item.strip()]
    if isinstance(value, list):
        return [str(item).strip().rstrip("/") for item in value if str(item).strip()]
    return value


class Settings(BaseSettings):
    """Application settings loaded from process environment and `backend/.env`."""

    model_config = SettingsConfigDict(
        env_prefix="AUDITRA_",
        env_file=ENV_FILE_PATH,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    environment: Literal["development", "test", "staging", "production"] = "development"
    app_name: str = "Auditra AI API"
    app_version: str = "0.1.0"
    database_url: str = Field(
        default="postgresql+psycopg://auditra:auditra_dev_password@localhost:5432/auditra_dev"
    )
    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:3000", "http://127.0.0.1:3000"]
    )
    trusted_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:3000", "http://127.0.0.1:3000"]
    )
    session_secret: str = Field(
        default=DEFAULT_DEV_SESSION_SECRET,
        min_length=16,
        repr=False,
    )
    allow_dev_header_auth: bool = False
    cookie_secure: bool | None = None
    session_idle_ttl_seconds: int = Field(default=1800, ge=60, le=86400)
    session_absolute_ttl_seconds: int = Field(default=43200, ge=300, le=604800)
    activation_token_ttl_seconds: int = Field(default=172800, ge=300, le=604800)
    login_rate_limit_max_attempts: int = Field(default=5, ge=1, le=100)
    login_rate_limit_window_seconds: int = Field(default=300, ge=10, le=3600)
    frontend_base_url: str = Field(default="http://localhost:3000")

    db_connect_timeout_seconds: int = Field(default=3, ge=1, le=30)
    db_check_timeout_ms: int = Field(default=2000, ge=250, le=10000)

    storage_backend: Literal["local", "s3"] = "local"
    evidence_storage_dir: Path = Field(default=Path("storage/evidence"))
    s3_endpoint_url: str | None = None
    s3_bucket: str | None = None
    s3_region: str = "us-east-1"
    s3_access_key_id: str | None = Field(default=None, repr=False)
    s3_secret_access_key: str | None = Field(default=None, repr=False)
    s3_prefix: str = "auditra"

    max_upload_bytes: int = Field(default=10_485_760, ge=1, le=104_857_600)
    max_image_pixels: int = Field(default=25_000_000, ge=1)
    max_images_per_submission: int = Field(default=20, ge=1, le=100)

    analysis_auto_dispatch: bool = True
    analysis_worker_count: int = Field(default=2, ge=1, le=8)
    analysis_poll_interval_seconds: float = Field(default=0.5, ge=0.05, le=60.0)
    analysis_lease_seconds: int = Field(default=120, ge=5, le=3600)

    worker_poll_interval_seconds: float = Field(default=1.0, ge=0.05, le=60.0)
    worker_overdue_sweep_interval_seconds: float = Field(default=60.0, ge=1.0, le=3600.0)
    worker_lease_seconds: int = Field(default=120, ge=5, le=3600)
    worker_max_attempts: int = Field(default=3, ge=1, le=5)
    worker_retry_backoff_seconds: int = Field(default=5, ge=0, le=300)

    gemini_api_key: str | None = Field(default=None, repr=False)
    gemini_model: str = Field(default="gemini-4-hydrogen", min_length=1)
    gemini_prompt_version: str = Field(default="b2-v1.0", min_length=1)
    gemini_timeout_seconds: int = Field(default=30, ge=1, le=120)

    @field_validator("database_url", mode="before")
    @classmethod
    def _normalize_postgres_driver(cls, value: object) -> object:
        if isinstance(value, str):
            trimmed = value.strip()
            if trimmed.startswith("postgres://"):
                return "postgresql+psycopg://" + trimmed[len("postgres://") :]
            if trimmed.startswith("postgresql://"):
                return "postgresql+psycopg://" + trimmed[len("postgresql://") :]
        return value

    @field_validator("cors_origins", "trusted_origins", mode="before")
    @classmethod
    def _parse_origins(cls, value: object) -> object:
        return _parse_origin_list(value)

    @field_validator(
        "gemini_api_key",
        "s3_endpoint_url",
        "s3_bucket",
        "s3_access_key_id",
        "s3_secret_access_key",
        mode="before",
    )
    @classmethod
    def _empty_string_to_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    def resolve_evidence_storage_dir(self) -> Path:
        """Resolve the private evidence storage directory deterministically."""
        if self.evidence_storage_dir.is_absolute():
            return self.evidence_storage_dir.resolve()
        return (BACKEND_DIR / self.evidence_storage_dir).resolve()

    def is_dev_header_auth_enabled(self) -> bool:
        """Return True only when local development header auth is explicitly enabled."""
        return self.environment == "development" and self.allow_dev_header_auth


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached settings instance."""
    return Settings()
