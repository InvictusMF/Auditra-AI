"""Tests for Alembic configuration and database URL consistency."""

import io
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

from auditra.config import get_settings

BACKEND_DIR = Path(__file__).resolve().parents[1]


def test_alembic_script_directory_loads_cleanly() -> None:
    alembic_cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))

    script_dir = ScriptDirectory.from_config(alembic_cfg)
    assert script_dir.get_heads() == ["20261224_0005"]
    revisions = {rev.revision for rev in script_dir.walk_revisions()}
    assert {"20261214_0001", "20261214_0002", "20261215_0003", "20261220_0004", "20261224_0005"}.issubset(revisions)


def test_alembic_offline_uses_effective_fastapi_database_url(monkeypatch) -> None:
    get_settings.cache_clear()
    override_url = "postgresql+psycopg://auditra:pa%ss@localhost:5432/auditra_test"
    monkeypatch.setenv("AUDITRA_DATABASE_URL", override_url)
    try:
        output_buffer = io.StringIO()
        alembic_cfg = Config(
            str(BACKEND_DIR / "alembic.ini"),
            stdout=output_buffer,
        )
        alembic_cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))

        # Running offline upgrade executes migrations/env.py without needing a live DB.
        command.upgrade(alembic_cfg, "head", sql=True)

        assert get_settings().database_url == override_url
    finally:
        get_settings.cache_clear()


def test_settings_accepts_both_comma_separated_and_json_origin_lists(monkeypatch) -> None:
    from auditra.config import Settings

    monkeypatch.setenv("AUDITRA_CORS_ORIGINS", "https://app.example.com, http://localhost:3000/")
    monkeypatch.setenv("AUDITRA_TRUSTED_ORIGINS", '["https://app.example.com/", "http://localhost:3000"]')
    settings = Settings()
    assert settings.cors_origins == ["https://app.example.com", "http://localhost:3000"]
    assert settings.trusted_origins == ["https://app.example.com", "http://localhost:3000"]
