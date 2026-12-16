"""Batch 2 integration tests for Argon2id session auth, CSRF, Origin, rate limiting, activation, and admin bootstrap."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import os
import subprocess
import sys

from fastapi.testclient import TestClient
from sqlalchemy import select

from auditra.bootstrap_admin import bootstrap_admin_account, main as bootstrap_main
from auditra.config import get_settings
from auditra.db import build_engine, build_session_factory, session_scope
from auditra.main import create_app
from auditra.models import Account, ActivationToken, AuthSession
from auditra.seed import CANONICAL_AUDIT_ID, CANONICAL_AUDITOR_USER_ID, CANONICAL_DEALER_USER_ID
from auditra.services.auth import (
    CSRF_COOKIE_NAME,
    SESSION_COOKIE_NAME,
    issue_activation_token,
    sha256_hex,
)
from tests.b2_helpers import (
    create_active_account,
    create_admin_via_bootstrap,
    csrf_headers,
    extract_activation_token,
    login_client,
)
from tests.pg_helpers import make_test_settings


def test_login_sets_hashed_session_cookies_csrf_and_rejects_bad_status(
    pg_test_url: str, seeded_pg, tmp_path
) -> None:
    settings = make_test_settings(
        database_url=pg_test_url,
        storage_dir=tmp_path / "auth_storage",
        environment="test",
    )
    create_active_account(
        settings,
        user_id="usr_admin_01",
        email="Admin@Voltra.Example",
        full_name="Asha Mehta",
        role="ADMIN",
        password="AdminPassword123!",
    )
    app = create_app(settings)
    client = TestClient(app)

    # Pending account (seeded dealer with no password_hash) fails closed with 403
    pending_resp = client.post(
        "/api/v1/auth/login",
        json={"email": "dealer.s17@voltra.example", "password": "AnyPassword123!"},
        headers={"Origin": "http://testserver"},
    )
    assert pending_resp.status_code == 403
    assert pending_resp.json()["error"]["code"] == "ACCOUNT_PENDING_ACTIVATION"

    # Successful login stores Argon2id hash and SHA-256 session/csrf digests (no raw secrets in DB)
    login_resp = client.post(
        "/api/v1/auth/login",
        json={"email": "  admin@voltra.example ", "password": "AdminPassword123!"},
        headers={"Origin": "http://testserver"},
    )
    assert login_resp.status_code == 200
    body = login_resp.json()
    assert body["account"]["user_id"] == "usr_admin_01"
    assert body["account"]["email"] == "admin@voltra.example"
    assert "password_hash" not in body["account"]
    csrf_token = body["csrf_token"]
    raw_session_cookie = login_resp.cookies.get(SESSION_COOKIE_NAME)
    assert raw_session_cookie
    assert CSRF_COOKIE_NAME in login_resp.cookies

    set_cookies = login_resp.headers.get_list("set-cookie")
    session_cookie_hdr = next(h for h in set_cookies if h.startswith(f"{SESSION_COOKIE_NAME}="))
    csrf_cookie_hdr = next(h for h in set_cookies if h.startswith(f"{CSRF_COOKIE_NAME}="))
    assert "HttpOnly" in session_cookie_hdr
    assert "SameSite=lax" in session_cookie_hdr or "SameSite=Lax" in session_cookie_hdr
    assert "HttpOnly" not in csrf_cookie_hdr

    engine = build_engine(settings)
    try:
        with session_scope(build_session_factory(engine)) as session:
            acct = session.get(Account, "usr_admin_01")
            assert acct is not None and acct.password_hash is not None
            assert acct.password_hash.startswith("$argon2id$")
            sess_row = session.execute(
                select(AuthSession).where(AuthSession.user_id == "usr_admin_01")
            ).scalar_one()
            assert sess_row.token_hash != raw_session_cookie
            assert sess_row.token_hash == sha256_hex(raw_session_cookie)
            assert sess_row.csrf_token_hash != csrf_token
            assert sess_row.csrf_token_hash == sha256_hex(csrf_token)
    finally:
        engine.dispose()

    # /auth/me rotates CSRF cleanly and returns account DTO
    me_resp = client.get("/api/v1/auth/me")
    assert me_resp.status_code == 200
    fresh_csrf = me_resp.json()["csrf_token"]

    # Wrong CSRF rejected on logout, valid CSRF + Origin revokes session
    bad_logout = client.post(
        "/api/v1/auth/logout",
        headers=csrf_headers("invalid-csrf"),
    )
    assert bad_logout.status_code == 403
    assert bad_logout.json()["error"]["code"] == "CSRF_INVALID"

    good_logout = client.post(
        "/api/v1/auth/logout",
        headers=csrf_headers(fresh_csrf),
    )
    assert good_logout.status_code == 204
    assert client.get("/api/v1/auth/me").status_code == 401
    app.state.engine.dispose()


def test_login_rate_limiting_returns_429(pg_test_url: str, seeded_pg, tmp_path) -> None:
    settings = make_test_settings(
        database_url=pg_test_url,
        storage_dir=tmp_path / "rl_storage",
        environment="test",
        login_rate_limit_max_attempts=3,
    )
    create_active_account(
        settings,
        user_id="usr_dealer_rl",
        email="rl.dealer@voltra.example",
        full_name="RL Dealer",
        role="DEALER",
        password="CorrectPassword123!",
    )
    app = create_app(settings)
    client = TestClient(app)

    for _ in range(2):
        resp = client.post(
            "/api/v1/auth/login",
            json={"email": "rl.dealer@voltra.example", "password": "WrongPassword999!"},
            headers={"Origin": "http://testserver"},
        )
        assert resp.status_code == 401
        assert resp.json()["error"]["code"] == "INVALID_CREDENTIALS"

    # 3rd failed attempt crosses max_attempts=3 threshold and triggers 429 lockout
    threshold_hit = client.post(
        "/api/v1/auth/login",
        json={"email": "rl.dealer@voltra.example", "password": "WrongPassword999!"},
        headers={"Origin": "http://testserver"},
    )
    assert threshold_hit.status_code == 429
    assert threshold_hit.json()["error"]["code"] == "RATE_LIMITED"

    blocked = client.post(
        "/api/v1/auth/login",
        json={"email": "rl.dealer@voltra.example", "password": "CorrectPassword123!"},
        headers={"Origin": "http://testserver"},
    )
    assert blocked.status_code == 429
    assert blocked.json()["error"]["code"] == "RATE_LIMITED"
    app.state.engine.dispose()


def test_session_expiry_rotation_password_change_and_disable_revocation(
    pg_test_url: str, seeded_pg, tmp_path
) -> None:
    settings = make_test_settings(
        database_url=pg_test_url,
        storage_dir=tmp_path / "exp_storage",
        environment="test",
    )
    create_active_account(
        settings,
        user_id="usr_admin_rot",
        email="admin.rot@voltra.example",
        full_name="Admin Rot",
        role="ADMIN",
        password="OldPassword123!",
    )
    create_active_account(
        settings,
        user_id="usr_dealer_rot",
        email="dealer.rot@voltra.example",
        full_name="Dealer Rot",
        role="DEALER",
        password="DealerPassword123!",
    )
    app = create_app(settings)

    # Dealer logs in cleanly in two independent sessions
    c1 = TestClient(app)
    c2 = TestClient(app)
    csrf1 = login_client(c1, email="dealer.rot@voltra.example", password="DealerPassword123!")
    login_client(c2, email="dealer.rot@voltra.example", password="DealerPassword123!")

    # Change password revokes c2 immediately and rotates c1's session token
    old_c1_cookie = c1.cookies.get(SESSION_COOKIE_NAME)
    cp = c1.post(
        "/api/v1/auth/change-password",
        json={
            "current_password": "DealerPassword123!",
            "new_password": "BrandNewPassword456!",
        },
        headers=csrf_headers(csrf1),
    )
    assert cp.status_code == 200
    assert c1.cookies.get(SESSION_COOKIE_NAME) != old_c1_cookie
    assert c2.get("/api/v1/auth/me").status_code == 401
    assert c1.get("/api/v1/auth/me").status_code == 200

    # Idle expiry fails closed
    engine = build_engine(settings)
    try:
        with session_scope(build_session_factory(engine)) as session:
            sess = session.execute(
                select(AuthSession).where(
                    AuthSession.user_id == "usr_dealer_rot",
                    AuthSession.revoked_at.is_(None),
                )
            ).scalar_one()
            sess.idle_expires_at = datetime.now(timezone.utc) - timedelta(seconds=5)
    finally:
        engine.dispose()
    assert c1.get("/api/v1/auth/me").status_code == 401

    # Fresh login, then ADMIN disables dealer -> immediate revocation
    csrf_fresh = login_client(c1, email="dealer.rot@voltra.example", password="BrandNewPassword456!")
    assert csrf_fresh
    admin_client = TestClient(app)
    admin_csrf = login_client(admin_client, email="admin.rot@voltra.example", password="OldPassword123!")
    dis = admin_client.post(
        "/api/v1/admin/accounts/usr_dealer_rot/disable",
        headers=csrf_headers(admin_csrf),
    )
    assert dis.status_code == 200
    assert dis.json()["status"] == "disabled"
    assert c1.get("/api/v1/auth/me").status_code == 401
    app.state.engine.dispose()


def test_activation_token_single_use_expiry_and_concurrent_consumption(
    pg_test_url: str, seeded_pg, tmp_path
) -> None:
    settings = make_test_settings(
        database_url=pg_test_url,
        storage_dir=tmp_path / "act_storage",
        environment="test",
    )
    create_active_account(
        settings,
        user_id="usr_admin_act",
        email="admin.act@voltra.example",
        full_name="Admin Act",
        role="ADMIN",
        password="AdminPassword123!",
    )
    app = create_app(settings)
    admin_client = TestClient(app)
    admin_csrf = login_client(admin_client, email="admin.act@voltra.example", password="AdminPassword123!")

    prov = admin_client.post(
        "/api/v1/admin/accounts",
        json={
            "email": "New.Auditor@Voltra.Example",
            "full_name": "Meera Nair",
            "role": "AUDITOR",
        },
        headers=csrf_headers(admin_csrf),
    )
    assert prov.status_code == 201
    token_1 = extract_activation_token(prov.json()["activation_url"])

    # Readonly validation does not consume token
    anon = TestClient(app)
    val = anon.get("/api/v1/auth/activate/validate", params={"token": token_1})
    assert val.status_code == 200
    assert val.json()["valid"] is True
    assert val.json()["email"] == "new.auditor@voltra.example"

    # Token is stored hashed in DB
    engine = build_engine(settings)
    try:
        with session_scope(build_session_factory(engine)) as session:
            tok = session.execute(
                select(ActivationToken).where(
                    ActivationToken.user_id == prov.json()["account"]["user_id"]
                )
            ).scalar_one()
            assert tok.token_hash != token_1
            assert tok.token_hash == sha256_hex(token_1)
    finally:
        engine.dispose()

    # Concurrent activation attempts: strictly ONE succeeds (200), others fail (409 or 410 Gone)
    def _try_activate(_idx: int) -> int:
        c = TestClient(app)
        res = c.post(
            "/api/v1/auth/activate",
            json={"token": token_1, "password": "AuditorActivated123!"},
            headers={"Origin": "http://testserver"},
        )
        return res.status_code

    with ThreadPoolExecutor(max_workers=4) as pool:
        statuses = list(pool.map(_try_activate, range(4)))
    assert statuses.count(200) == 1
    assert all(code in {200, 409, 410} for code in statuses)

    # Reusing already consumed token fails with 410 Gone (TOKEN_ALREADY_USED)
    reuse = anon.get("/api/v1/auth/activate/validate", params={"token": token_1})
    assert reuse.status_code == 410
    assert reuse.json()["error"]["code"] == "TOKEN_ALREADY_USED"

    # Activated auditor can log in cleanly
    login_client(anon, email="new.auditor@voltra.example", password="AuditorActivated123!")

    # Expired activation token is rejected cleanly
    engine = build_engine(settings)
    try:
        with session_scope(build_session_factory(engine)) as session:
            pending_acct = Account(
                user_id="usr_pending_exp",
                email="pending.exp@voltra.example",
                full_name="Pending Exp",
                role="AUDITOR",
                status="pending_activation",
            )
            session.add(pending_acct)
            session.flush()
            tok_row, raw_exp, _url = issue_activation_token(
                session,
                account=pending_acct,
                created_by="usr_admin_act",
                settings=settings,
            )
            tok_row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    finally:
        engine.dispose()

    exp_res = anon.post(
        "/api/v1/auth/activate",
        json={"token": raw_exp, "password": "ValidPassword123!"},
        headers={"Origin": "http://testserver"},
    )
    assert exp_res.status_code == 410
    assert exp_res.json()["error"]["code"] == "TOKEN_EXPIRED"
    app.state.engine.dispose()


def test_origin_csrf_https_secure_cookies_and_dev_header_fail_closed(
    pg_test_url: str, seeded_pg, tmp_path
) -> None:
    prod_settings = make_test_settings(
        database_url=pg_test_url,
        storage_dir=tmp_path / "prod_sec",
        environment="production",
        allow_dev_header_auth=True,  # Even if opted in, prod MUST fail closed for dev headers
        trusted_origins=["https://app.auditra.example"],
    )
    create_active_account(
        prod_settings,
        user_id="usr_prod_admin",
        email="prod.admin@voltra.example",
        full_name="Prod Admin",
        role="ADMIN",
        password="ProdAdminPassword123!",
    )
    app = create_app(prod_settings)
    client = TestClient(app, base_url="https://app.auditra.example")

    # Untrusted Origin rejected
    bad_origin = client.post(
        "/api/v1/auth/login",
        json={"email": "prod.admin@voltra.example", "password": "ProdAdminPassword123!"},
        headers={"Origin": "https://evil.example"},
    )
    assert bad_origin.status_code == 403
    assert bad_origin.json()["error"]["code"] == "ORIGIN_UNTRUSTED"

    # Trusted HTTPS origin succeeds and sets Secure cookie flag
    ok_login = client.post(
        "/api/v1/auth/login",
        json={"email": "prod.admin@voltra.example", "password": "ProdAdminPassword123!"},
        headers={"Origin": "https://app.auditra.example"},
    )
    assert ok_login.status_code == 200
    assert any("Secure" in h for h in ok_login.headers.get_list("set-cookie"))
    csrf_tok = ok_login.json()["csrf_token"]

    # Combining session cookie with X-Auditra-User-Id header must be rejected on legacy & B2 routes
    combo = client.get(
        f"/api/v1/audits/{CANONICAL_AUDIT_ID}",
        headers={"X-Auditra-User-Id": CANONICAL_DEALER_USER_ID},
    )
    assert combo.status_code == 403

    # Production with dev header alone rejects cleanly (no cookie -> 401)
    anon = TestClient(app)
    assert (
        anon.get(
            f"/api/v1/audits/{CANONICAL_AUDIT_ID}",
            headers={"X-Auditra-User-Id": CANONICAL_DEALER_USER_ID},
        ).status_code
        == 401
    )

    # Admin mutation without Origin or CSRF rejected
    no_csrf = client.post(
        "/api/v1/admin/outlets",
        json={"code": "VOL-99", "name": "No CSRF"},
        headers={"Origin": "https://app.auditra.example"},
    )
    assert no_csrf.status_code == 403
    assert no_csrf.json()["error"]["code"] == "CSRF_INVALID"

    # Valid Origin + CSRF succeeds
    ok_outlet = client.post(
        "/api/v1/admin/outlets",
        json={"code": "VOL-99", "name": "Prod Outlet"},
        headers=csrf_headers(csrf_tok, origin="https://app.auditra.example"),
    )
    assert ok_outlet.status_code == 201
    app.state.engine.dispose()


def test_bootstrap_admin_cli_is_idempotent_and_safe(pg_test_url: str, seeded_pg) -> None:
    prev_db = os.environ.get("AUDITRA_DATABASE_URL")
    prev_pw = os.environ.get("AUDITRA_BOOTSTRAP_ADMIN_PASSWORD")
    os.environ["AUDITRA_DATABASE_URL"] = pg_test_url
    os.environ["AUDITRA_BOOTSTRAP_ADMIN_PASSWORD"] = "BootstrapPass123!"
    get_settings.cache_clear()
    try:
        rc1 = bootstrap_main(["--email", "Admin.Lead@Voltra.Example", "--full-name", "Admin Lead"])
        assert rc1 == 0

        # Repeat invocation updates cleanly without duplicating rows
        os.environ["AUDITRA_BOOTSTRAP_ADMIN_PASSWORD"] = "BootstrapPass456!"
        rc2 = bootstrap_main(["--email", "admin.lead@voltra.example", "--full-name", "Admin Lead v2"])
        assert rc2 == 0

        engine = build_engine(get_settings())
        try:
            with session_scope(build_session_factory(engine)) as session:
                matches = (
                    session.execute(
                        select(Account).where(Account.email == "admin.lead@voltra.example")
                    )
                    .scalars()
                    .all()
                )
                assert len(matches) == 1
                assert matches[0].role == "ADMIN"
                assert matches[0].status == "active"
                assert matches[0].full_name == "Admin Lead v2"
        finally:
            engine.dispose()

        # Subprocess smoke test using --password-stdin
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "auditra.bootstrap_admin",
                "--email",
                "subproc.admin@voltra.example",
                "--full-name",
                "Subproc Admin",
                "--password-stdin",
            ],
            input="SubprocStrong123!\n",
            text=True,
            capture_output=True,
            env={**os.environ, "AUDITRA_DATABASE_URL": pg_test_url},
            check=False,
        )
        assert proc.returncode == 0, proc.stderr
        assert "SubprocStrong123!" not in proc.stdout
        assert "SubprocStrong123!" not in proc.stderr
    finally:
        if prev_db is None:
            os.environ.pop("AUDITRA_DATABASE_URL", None)
        else:
            os.environ["AUDITRA_DATABASE_URL"] = prev_db
        if prev_pw is None:
            os.environ.pop("AUDITRA_BOOTSTRAP_ADMIN_PASSWORD", None)
        else:
            os.environ["AUDITRA_BOOTSTRAP_ADMIN_PASSWORD"] = prev_pw
        get_settings.cache_clear()
