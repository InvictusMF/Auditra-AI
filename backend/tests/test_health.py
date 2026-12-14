"""Tests for liveness and readiness HTTP health endpoints."""

from fastapi.testclient import TestClient

from auditra.api.health import verify_database_connectivity
from auditra.config import Settings
from auditra.main import create_app


def _make_unreachable_settings() -> Settings:
    return Settings(
        environment="test",
        database_url="postgresql+psycopg://auditra:secret_pw@127.0.0.1:1/nonexistent_db",
        db_connect_timeout_seconds=1,
        db_check_timeout_ms=500,
    )


def test_health_live_succeeds_independently_of_database() -> None:
    app = create_app(_make_unreachable_settings())
    client = TestClient(app)

    response = client.get("/health/live")

    assert response.status_code == 200
    assert response.json() == {
        "status": "live",
        "service": "auditra-api",
        "version": "0.1.0",
    }


def test_health_ready_returns_503_safely_when_database_is_unreachable() -> None:
    app = create_app(_make_unreachable_settings())
    client = TestClient(app)

    response = client.get("/health/ready")

    assert response.status_code == 503
    body = response.json()
    assert body == {
        "status": "unavailable",
        "service": "auditra-api",
        "database": "unavailable",
        "detail": "Database connectivity check failed.",
    }
    raw_text = response.text
    assert "secret_pw" not in raw_text
    assert "nonexistent_db" not in raw_text
    assert "postgresql" not in raw_text


def test_health_ready_returns_200_when_database_check_passes() -> None:
    app = create_app(_make_unreachable_settings())
    app.dependency_overrides[verify_database_connectivity] = lambda: True
    client = TestClient(app)

    response = client.get("/health/ready")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "service": "auditra-api",
        "database": "connected",
        "detail": None,
    }


def test_settings_normalizes_postgres_url_and_comma_separated_cors_origins() -> None:
    cfg_pg = Settings(
        environment="production",
        database_url="postgres://user:pass@db.example.com:5432/auditra_prod",
        cors_origins="https://auditra-ai-tawny.vercel.app, http://localhost:3000",  # type: ignore[arg-type]
    )
    assert cfg_pg.database_url == "postgresql+psycopg://user:pass@db.example.com:5432/auditra_prod"
    assert cfg_pg.cors_origins == [
        "https://auditra-ai-tawny.vercel.app",
        "http://localhost:3000",
    ]

    cfg_postgresql = Settings(
        environment="production",
        database_url="postgresql://user:pass@db.example.com:5432/auditra_prod",
    )
    assert (
        cfg_postgresql.database_url
        == "postgresql+psycopg://user:pass@db.example.com:5432/auditra_prod"
    )


def test_health_live_uses_app_state_settings_override() -> None:
    custom = Settings(
        environment="test",
        app_version="0.9.9",
        database_url="postgresql+psycopg://auditra:secret_pw@127.0.0.1:1/nonexistent_db",
    )
    app = create_app(custom)
    client = TestClient(app)

    response = client.get("/health/live")
    assert response.status_code == 200
    assert response.json()["version"] == "0.9.9"
