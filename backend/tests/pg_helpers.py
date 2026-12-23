"""Shared helpers and safety guards for PostgreSQL and image tests."""

from __future__ import annotations

from io import BytesIO
import os
from pathlib import Path

from alembic import command
from alembic.config import Config
from PIL import Image
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url

from auditra.config import Settings, get_settings

BACKEND_DIR = Path(__file__).resolve().parents[1]
_PROTECTED_DB_NAMES = frozenset({"auditra_dev", "postgres", "template0", "template1"})


def resolve_safe_test_database_url() -> str:
    """Resolve a disposable PostgreSQL test URL and refuse protected databases."""
    explicit = os.environ.get("AUDITRA_TEST_DATABASE_URL", "").strip()
    if explicit:
        raw_url = explicit
    else:
        base_url = make_url(get_settings().database_url)
        raw_url = base_url.set(database="auditra_test").render_as_string(
            hide_password=False
        )

    parsed = make_url(raw_url)
    if not parsed.drivername.startswith("postgresql"):
        raise RuntimeError(f"Test database must use PostgreSQL, got: {parsed.drivername}")

    db_name = (parsed.database or "").strip()
    if not db_name or db_name in _PROTECTED_DB_NAMES or not db_name.endswith("_test"):
        raise RuntimeError(
            f"Refusing destructive test operations on non-test database '{db_name}'. "
            "Database name must end with '_test'."
        )
    return parsed.render_as_string(hide_password=False)


def ensure_test_database_exists(test_url: str) -> None:
    """Create the disposable `_test` PostgreSQL database if it does not exist."""
    parsed = make_url(test_url)
    db_name = parsed.database
    assert db_name is not None and db_name.endswith("_test")

    admin_url = parsed.set(database="postgres").render_as_string(hide_password=False)
    admin_engine = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        with admin_engine.connect() as conn:
            exists = conn.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :db_name"),
                {"db_name": db_name},
            ).scalar()
            if not exists:
                safe_ident = db_name.replace('"', '""')
                conn.execute(text(f'CREATE DATABASE "{safe_ident}"'))
    finally:
        admin_engine.dispose()


def build_alembic_config() -> Config:
    """Load the repository Alembic config pointing at `backend/migrations`."""
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    return cfg


def upgrade_test_database(test_url: str) -> None:
    """Run Alembic `upgrade head` against the isolated test database."""
    prev = os.environ.get("AUDITRA_DATABASE_URL")
    os.environ["AUDITRA_DATABASE_URL"] = test_url
    get_settings.cache_clear()
    try:
        command.upgrade(build_alembic_config(), "head")
    finally:
        if prev is None:
            os.environ.pop("AUDITRA_DATABASE_URL", None)
        else:
            os.environ["AUDITRA_DATABASE_URL"] = prev
        get_settings.cache_clear()


def truncate_all_tables(engine: Engine) -> None:
    """Clear all Batch 1 and Batch 2 tables in the disposable test database."""
    parsed = make_url(str(engine.url))
    if not (parsed.database or "").endswith("_test"):
        raise RuntimeError("Refusing to truncate non-test database.")

    with engine.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE TABLE "
                "idempotency_records, report_snapshots, notifications, outlet_rule_streaks, "
                "proof_verification_decisions, correction_proof_attempts, corrective_tasks, "
                "audit_baseline_items, audit_baselines, training_export_exclusions, "
                "evidence_derivations, privacy_consents, reuse_candidates, "
                "submission_evidence_links, upload_intents, upload_batches, "
                "required_view_slots, focus_areas, checklist_groups, "
                "audit_events, retake_requests, human_review_decisions, "
                "analysis_findings, analysis_jobs, na_requests, "
                "submission_evidence, submissions, evidence, audit_rules, audits, "
                "checklist_rules, checklists, reference_images, outlets, companies, "
                "activation_tokens, auth_sessions, login_rate_limits, accounts "
                "RESTART IDENTITY CASCADE"
            )
        )


def make_test_settings(
    *,
    database_url: str,
    storage_dir: Path,
    environment: str = "test",
    allow_dev_header_auth: bool = False,
    trusted_origins: list[str] | None = None,
    max_upload_bytes: int = 10_485_760,
    max_image_pixels: int = 25_000_000,
    analysis_auto_dispatch: bool = False,
    analysis_worker_count: int = 2,
    analysis_poll_interval_seconds: float = 0.05,
    analysis_lease_seconds: int = 120,
    login_rate_limit_max_attempts: int = 5,
) -> Settings:
    """Construct isolated Settings for API tests."""
    return Settings(
        environment=environment,  # type: ignore[arg-type]
        database_url=database_url,
        evidence_storage_dir=storage_dir,
        allow_dev_header_auth=allow_dev_header_auth,
        trusted_origins=(
            trusted_origins
            if trusted_origins is not None
            else ["http://localhost:3000", "http://testserver"]
        ),
        max_upload_bytes=max_upload_bytes,
        max_image_pixels=max_image_pixels,
        analysis_auto_dispatch=analysis_auto_dispatch,
        analysis_worker_count=analysis_worker_count,
        analysis_poll_interval_seconds=analysis_poll_interval_seconds,
        analysis_lease_seconds=analysis_lease_seconds,
        login_rate_limit_max_attempts=login_rate_limit_max_attempts,
        gemini_api_key=None,
    )


def make_image_bytes(
    image_format: str,
    *,
    size: tuple[int, int] = (32, 24),
    color: tuple[int, int, int] = (24, 120, 200),
) -> bytes:
    """Generate valid static JPEG, PNG, or WebP bytes in memory."""
    buf = BytesIO()
    img = Image.new("RGB", size, color)
    img.save(buf, format=image_format)
    return buf.getvalue()


def make_animated_webp_bytes() -> bytes:
    """Generate a multi-frame animated WebP image."""
    frame1 = Image.new("RGB", (16, 16), (255, 0, 0))
    frame2 = Image.new("RGB", (16, 16), (0, 255, 0))
    buf = BytesIO()
    frame1.save(
        buf,
        format="WEBP",
        save_all=True,
        append_images=[frame2],
        duration=100,
    )
    return buf.getvalue()
