"""Pytest fixtures for isolated PostgreSQL integration tests."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
import sys

_BACKEND_DIR = str(Path(__file__).resolve().parents[1])
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

import pytest
from sqlalchemy import Engine

from auditra import db as auditra_db
from auditra.config import Settings
from auditra.db import build_engine, build_session_factory, session_scope
from auditra.seed import seed_canonical_batch1, seed_canonical_batch2
from tests.pg_helpers import (
    ensure_test_database_exists,
    make_test_settings,
    resolve_safe_test_database_url,
    truncate_all_tables,
    upgrade_test_database,
)


@pytest.fixture(scope="session")
def pg_test_url() -> str:
    """Ensure the disposable `_test` PostgreSQL DB exists and is migrated to head."""
    test_url = resolve_safe_test_database_url()
    ensure_test_database_exists(test_url)
    upgrade_test_database(test_url)
    return test_url


@pytest.fixture(scope="session")
def pg_engine(pg_test_url: str) -> Iterator[Engine]:
    """Session-scoped SQLAlchemy engine bound to the disposable `_test` DB."""
    settings = Settings(environment="test", database_url=pg_test_url)
    engine = build_engine(settings)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture(autouse=True)
def _dispose_test_engines(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Ensure every engine created by tests is disposed cleanly at teardown."""
    created_engines: list[Engine] = []
    orig_build_engine = auditra_db.build_engine

    def _tracked_build_engine(settings: Settings | None = None) -> Engine:
        engine = orig_build_engine(settings)
        created_engines.append(engine)
        return engine

    monkeypatch.setattr(auditra_db, "build_engine", _tracked_build_engine)
    import auditra.main as auditra_main

    monkeypatch.setattr(auditra_main, "build_engine", _tracked_build_engine)
    try:
        yield
    finally:
        for engine in created_engines:
            engine.dispose()


@pytest.fixture()
def seeded_pg(pg_engine: Engine, pg_test_url: str, tmp_path: Path) -> Settings:
    """Truncate test DB, re-seed canonical Batch 1 data, and return isolated Settings."""
    truncate_all_tables(pg_engine)
    session_factory = build_session_factory(pg_engine)
    with session_scope(session_factory) as session:
        seed_canonical_batch1(session)
        seed_canonical_batch2(session)
    return make_test_settings(
        database_url=pg_test_url,
        storage_dir=tmp_path / "evidence_storage",
        environment="test",
    )
