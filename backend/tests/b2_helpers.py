"""Shared test helpers for Batch 2 PostgreSQL integration tests."""

from __future__ import annotations

from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient

from auditra.bootstrap_admin import bootstrap_admin_account
from auditra.config import Settings
from auditra.db import build_engine, build_session_factory, session_scope
from auditra.models import Account
from auditra.services.auth import CSRF_COOKIE_NAME, SESSION_COOKIE_NAME, hash_password


def extract_activation_token(activation_url: str) -> str:
    """Extract the `token=` query parameter from a generated activation URL."""
    parsed = urlparse(activation_url)
    tokens = parse_qs(parsed.query).get("token", [])
    assert tokens, f"No token found in activation_url={activation_url!r}"
    return tokens[0]


def create_active_account(
    settings: Settings,
    *,
    user_id: str,
    email: str,
    full_name: str,
    role: str,
    password: str = "StrongPass123!",
) -> Account:
    """Insert or activate an account with an Argon2id password directly in test DB."""
    engine = build_engine(settings)
    try:
        with session_scope(build_session_factory(engine)) as session:
            existing = session.get(Account, user_id)
            pw_hash = hash_password(password)
            if existing is not None:
                existing.email = email.strip().lower()
                existing.full_name = full_name
                existing.role = role
                existing.status = "active"
                existing.password_hash = pw_hash
                existing.disabled_at = None
                session.flush()
                session.expunge(existing)
                return existing

            acct = Account(
                user_id=user_id,
                email=email.strip().lower(),
                full_name=full_name,
                role=role,
                status="active",
                password_hash=pw_hash,
            )
            session.add(acct)
            session.flush()
            session.expunge(acct)
            return acct
    finally:
        engine.dispose()


def create_admin_via_bootstrap(
    settings: Settings,
    *,
    email: str = "admin@voltra.example",
    full_name: str = "Admin User",
    password: str = "AdminStrong123!",
) -> Account:
    """Bootstrap an active ADMIN account using the production CLI service function."""
    engine = build_engine(settings)
    try:
        with session_scope(build_session_factory(engine)) as session:
            acct, _action = bootstrap_admin_account(
                session,
                email=email,
                full_name=full_name,
                password=password,
            )
            session.expunge(acct)
            return acct
    finally:
        engine.dispose()


def login_client(
    client: TestClient,
    *,
    email: str,
    password: str,
    origin: str = "http://testserver",
) -> str:
    """Authenticate a TestClient session and return its active CSRF token."""
    resp = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
        headers={"Origin": origin},
    )
    assert resp.status_code == 200, resp.text
    assert SESSION_COOKIE_NAME in resp.cookies
    assert CSRF_COOKIE_NAME in resp.cookies
    return resp.json()["csrf_token"]


def csrf_headers(csrf_token: str, origin: str = "http://testserver") -> dict[str, str]:
    """Build standard CSRF + Origin headers for Batch 2 state-changing requests."""
    return {
        "X-CSRF-Token": csrf_token,
        "Origin": origin,
    }
