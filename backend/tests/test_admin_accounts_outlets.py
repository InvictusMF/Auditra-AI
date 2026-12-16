"""Batch 2 integration tests for administrative overview, accounts, and outlets APIs."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from auditra.main import create_app
from auditra.seed import (
    CANONICAL_AUDITOR_USER_ID,
    CANONICAL_AUDIT_ID,
    CANONICAL_CHECKLIST_ID,
    CANONICAL_CHECKLIST_VERSION,
)
from tests.b2_helpers import (
    create_active_account,
    csrf_headers,
    extract_activation_token,
    login_client,
)
from tests.pg_helpers import make_test_settings


def test_admin_overview_and_account_lifecycle(pg_test_url: str, seeded_pg, tmp_path) -> None:
    settings = make_test_settings(
        database_url=pg_test_url,
        storage_dir=tmp_path / "admin_acc_storage",
        environment="test",
    )
    create_active_account(
        settings,
        user_id="usr_admin_mgr",
        email="admin.mgr@voltra.example",
        full_name="Admin Manager",
        role="ADMIN",
        password="AdminPassword123!",
    )
    app = create_app(settings)
    client = TestClient(app)
    csrf = login_client(client, email="admin.mgr@voltra.example", password="AdminPassword123!")

    # Overview reflects seeded active outlets & assigned audit
    ov = client.get("/api/v1/admin/overview")
    assert ov.status_code == 200
    ov_data = ov.json()
    assert ov_data["total_outlets"] >= 2
    assert ov_data["total_assigned_audits"] >= 1
    assert isinstance(ov_data["recent_activity"], list)

    # Create pending account + normalized email + duplicate 409 DUPLICATE_EMAIL
    prov = client.post(
        "/api/v1/admin/accounts",
        json={"email": "  Aud.One@Voltra.Example ", "full_name": "Auditor One", "role": "AUDITOR"},
        headers=csrf_headers(csrf),
    )
    assert prov.status_code == 201
    uid = prov.json()["account"]["user_id"]
    assert prov.json()["account"]["email"] == "aud.one@voltra.example"
    assert prov.json()["account"]["status"] == "pending_activation"
    first_tok = extract_activation_token(prov.json()["activation_url"])

    dup = client.post(
        "/api/v1/admin/accounts",
        json={"email": "aud.one@voltra.example", "full_name": "Dup", "role": "AUDITOR"},
        headers=csrf_headers(csrf),
    )
    assert dup.status_code == 409
    assert dup.json()["error"]["code"] == "DUPLICATE_EMAIL"

    # Pagination & filtering on /admin/accounts
    lst = client.get("/api/v1/admin/accounts", params={"role": "AUDITOR", "search": "aud.one"})
    assert lst.status_code == 200
    assert lst.json()["total"] == 1
    assert lst.json()["items"][0]["user_id"] == uid

    # Reissue activation invalidates first token and issues working second token
    reissued = client.post(
        f"/api/v1/admin/accounts/{uid}/reissue-activation",
        headers=csrf_headers(csrf),
    )
    assert reissued.status_code == 200
    second_tok = extract_activation_token(reissued.json()["activation_url"])
    assert first_tok != second_tok
    assert client.get("/api/v1/auth/activate/validate", params={"token": first_tok}).status_code == 410
    assert client.get("/api/v1/auth/activate/validate", params={"token": second_tok}).status_code == 200

    # Update, disable, enable
    upd = client.patch(
        f"/api/v1/admin/accounts/{uid}",
        json={"full_name": "Auditor One Updated"},
        headers=csrf_headers(csrf),
    )
    assert upd.status_code == 200
    assert upd.json()["full_name"] == "Auditor One Updated"

    dis = client.post(f"/api/v1/admin/accounts/{uid}/disable", headers=csrf_headers(csrf))
    assert dis.status_code == 200 and dis.json()["status"] == "disabled"

    en = client.post(f"/api/v1/admin/accounts/{uid}/enable", headers=csrf_headers(csrf))
    assert en.status_code == 200 and en.json()["status"] == "pending_activation"

    # Admin cannot disable own active account
    self_dis = client.post("/api/v1/admin/accounts/usr_admin_mgr/disable", headers=csrf_headers(csrf))
    assert self_dis.status_code == 409
    app.state.engine.dispose()


def test_admin_outlets_crud_uppercase_codes_and_archive_conflict(
    pg_test_url: str, seeded_pg, tmp_path
) -> None:
    settings = make_test_settings(
        database_url=pg_test_url,
        storage_dir=tmp_path / "admin_outlets_storage",
        environment="test",
    )
    create_active_account(
        settings,
        user_id="usr_admin_out",
        email="admin.out@voltra.example",
        full_name="Admin Out",
        role="ADMIN",
        password="AdminPassword123!",
    )
    create_active_account(
        settings,
        user_id="usr_dealer_new",
        email="dealer.new@voltra.example",
        full_name="New Dealer",
        role="DEALER",
        password="DealerPassword123!",
    )
    create_active_account(
        settings,
        user_id=CANONICAL_AUDITOR_USER_ID,
        email="auditor1@voltra.example",
        full_name="Rohan Kulkarni",
        role="AUDITOR",
        password="AuditorPassword123!",
    )
    app = create_app(settings)
    client = TestClient(app)
    csrf = login_client(client, email="admin.out@voltra.example", password="AdminPassword123!")

    # Outlet code normalized uppercase + duplicate code rejected with DUPLICATE_OUTLET_CODE
    out = client.post(
        "/api/v1/admin/outlets",
        json={
            "code": "  vol-pune-09 ",
            "name": "Voltra Pune Koregaon",
            "city": "Pune",
            "region": "West",
            "assigned_dealer_user_id": "usr_dealer_new",
        },
        headers=csrf_headers(csrf),
    )
    assert out.status_code == 201
    oid = out.json()["outlet_id"]
    assert out.json()["code"] == "VOL-PUNE-09"
    assert out.json()["assigned_dealer_user_id"] == "usr_dealer_new"

    dup_out = client.post(
        "/api/v1/admin/outlets",
        json={"code": "VOL-PUNE-09", "name": "Duplicate"},
        headers=csrf_headers(csrf),
    )
    assert dup_out.status_code == 409
    assert dup_out.json()["error"]["code"] == "DUPLICATE_OUTLET_CODE"

    # Cannot assign non-DEALER as outlet dealer
    bad_role = client.patch(
        f"/api/v1/admin/outlets/{oid}",
        json={"assigned_dealer_user_id": CANONICAL_AUDITOR_USER_ID},
        headers=csrf_headers(csrf),
    )
    assert bad_role.status_code == 422

    # Assign audit -> archiving outlet with incomplete audit returns OUTLET_HAS_ACTIVE_WORK
    aud_res = client.post(
        "/api/v1/audits",
        json={
            "outlet_id": oid,
            "checklist_id": CANONICAL_CHECKLIST_ID,
            "checklist_version": CANONICAL_CHECKLIST_VERSION,
            "assigned_auditor_user_id": CANONICAL_AUDITOR_USER_ID,
            "due_at": (datetime.now(timezone.utc) + timedelta(days=5)).isoformat().replace("+00:00", "Z"),
        },
        headers=csrf_headers(csrf),
    )
    assert aud_res.status_code == 201

    arch_blocked = client.post(
        f"/api/v1/admin/outlets/{oid}/archive",
        json={"reason": "Closing store"},
        headers=csrf_headers(csrf),
    )
    assert arch_blocked.status_code == 409
    assert arch_blocked.json()["error"]["code"] == "OUTLET_HAS_ACTIVE_WORK"

    # Archiving outlet with zero incomplete audits succeeds cleanly
    arch_ok = client.post(
        "/api/v1/admin/outlets/outlet_voltra_s22/archive",
        json={"reason": "Store relocated"},
        headers=csrf_headers(csrf),
    )
    assert arch_ok.status_code == 200
    assert arch_ok.json()["status"] == "archived"

    # Canonical seeded outlet cannot be archived while seeded canonical audit is active
    arch_canon = client.post(
        "/api/v1/admin/outlets/outlet_voltra_s17/archive",
        headers=csrf_headers(csrf),
    )
    assert arch_canon.status_code == 409
    assert arch_canon.json()["error"]["code"] == "OUTLET_HAS_ACTIVE_WORK"
    assert client.get(f"/api/v1/audits/{CANONICAL_AUDIT_ID}").status_code == 200
    app.state.engine.dispose()
