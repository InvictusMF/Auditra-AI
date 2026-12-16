"""Batch 2 RBAC isolation, private media security, and immediate reassignment revocation tests."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from auditra.db import build_engine, build_session_factory, session_scope
from auditra.main import create_app
from auditra.models import Outlet
from auditra.seed import (
    CANONICAL_AUDITOR_USER_ID,
    CANONICAL_AUDIT_ID,
    CANONICAL_CHECKLIST_ID,
    CANONICAL_CHECKLIST_VERSION,
    CANONICAL_DEALER_USER_ID,
    CANONICAL_OUTLET_ID,
    CANONICAL_RULE_ID,
)
from tests.b2_helpers import create_active_account, csrf_headers, login_client
from tests.pg_helpers import make_image_bytes, make_test_settings


def test_rbac_matrix_reassignment_revocation_and_private_media_headers(
    pg_test_url: str, seeded_pg, tmp_path
) -> None:
    settings = make_test_settings(
        database_url=pg_test_url,
        storage_dir=tmp_path / "rbac_storage",
        environment="test",
    )
    create_active_account(
        settings,
        user_id="usr_admin_rbac",
        email="admin.rbac@voltra.example",
        full_name="Admin RBAC",
        role="ADMIN",
        password="AdminPassword123!",
    )
    create_active_account(
        settings,
        user_id=CANONICAL_AUDITOR_USER_ID,
        email="auditor1@voltra.example",
        full_name="Rohan Kulkarni",
        role="AUDITOR",
        password="Auditor1Password123!",
    )
    create_active_account(
        settings,
        user_id="usr_auditor_02",
        email="auditor2@voltra.example",
        full_name="Priya Nair",
        role="AUDITOR",
        password="Auditor2Password123!",
    )
    create_active_account(
        settings,
        user_id=CANONICAL_DEALER_USER_ID,
        email="dealer.s17@voltra.example",
        full_name="Neha Kapoor",
        role="DEALER",
        password="Dealer1Password123!",
    )
    create_active_account(
        settings,
        user_id="usr_dealer_s22",
        email="dealer.s22@voltra.example",
        full_name="Vikram Seth",
        role="DEALER",
        password="Dealer2Password123!",
    )

    app = create_app(settings)
    admin_client = TestClient(app)
    aud1_client = TestClient(app)
    aud2_client = TestClient(app)
    dealer1_client = TestClient(app)
    dealer2_client = TestClient(app)

    admin_csrf = login_client(admin_client, email="admin.rbac@voltra.example", password="AdminPassword123!")
    aud1_csrf = login_client(aud1_client, email="auditor1@voltra.example", password="Auditor1Password123!")
    aud2_csrf = login_client(aud2_client, email="auditor2@voltra.example", password="Auditor2Password123!")
    dealer1_csrf = login_client(dealer1_client, email="dealer.s17@voltra.example", password="Dealer1Password123!")
    dealer2_csrf = login_client(dealer2_client, email="dealer.s22@voltra.example", password="Dealer2Password123!")

    # Non-admins cannot reach /api/v1/admin/*
    for c, csrf in ((aud1_client, aud1_csrf), (dealer1_client, dealer1_csrf)):
        assert c.get("/api/v1/admin/overview").status_code == 403
        assert c.get("/api/v1/admin/accounts").status_code == 403
        assert c.get("/api/v1/admin/outlets").status_code == 403
        assert (
            c.post(
                "/api/v1/admin/outlets",
                json={"code": "BAD-01", "name": "Unauthorized"},
                headers=csrf_headers(csrf),
            ).status_code
            == 403
        )

    # Dealer1 uploads evidence & submits canonical audit
    up = dealer1_client.post(
        f"/api/v1/audits/{CANONICAL_AUDIT_ID}/evidence",
        data={"rule_id": CANONICAL_RULE_ID},
        files={"file": ("counter.jpg", make_image_bytes("JPEG"), "image/jpeg")},
        headers=csrf_headers(dealer1_csrf),
    )
    assert up.status_code == 201
    ev_id = up.json()["evidence_id"]

    # ADMIN and unassigned AUDITOR cannot upload dealer evidence
    for c, csrf in ((admin_client, admin_csrf), (aud1_client, aud1_csrf), (dealer2_client, dealer2_csrf)):
        assert (
            c.post(
                f"/api/v1/audits/{CANONICAL_AUDIT_ID}/evidence",
                data={"rule_id": CANONICAL_RULE_ID},
                files={"file": ("counter.jpg", make_image_bytes("JPEG"), "image/jpeg")},
                headers=csrf_headers(csrf),
            ).status_code
            == 403
        )

    sub = dealer1_client.post(
        f"/api/v1/audits/{CANONICAL_AUDIT_ID}/submissions",
        json={"idempotency_key": "idem_rbac_1", "submission_type": "initial"},
        headers=csrf_headers(dealer1_csrf),
    )
    assert sub.status_code == 202

    # Private evidence media checks: authorized users see private cache headers; unrelated users 403
    for ok_c in (dealer1_client, aud1_client, admin_client):
        media = ok_c.get(f"/api/v1/evidence/{ev_id}/file")
        assert media.status_code == 200
        assert media.headers.get("cache-control") == "private, no-store"
        assert media.headers.get("x-content-type-options") == "nosniff"
    for denied_c in (aud2_client, dealer2_client, TestClient(app)):
        assert denied_c.get(f"/api/v1/evidence/{ev_id}/file").status_code in {401, 403}

    # DEALER cannot read /finding or /review, ADMIN cannot mutate review decisions
    assert dealer1_client.get(f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/{CANONICAL_RULE_ID}/finding").status_code == 403
    assert dealer1_client.get(f"/api/v1/audits/{CANONICAL_AUDIT_ID}/review").status_code == 403
    assert (
        admin_client.post(
            f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/{CANONICAL_RULE_ID}/decision",
            json={"decision_type": "manual_decision", "final_outcome": "pass", "reason": "Admin forbidden"},
            headers=csrf_headers(admin_csrf),
        ).status_code
        == 403
    )

    # Admin can read /review read-only; Assigned Auditor 1 can read /review
    assert admin_client.get(f"/api/v1/audits/{CANONICAL_AUDIT_ID}/review").status_code == 200
    assert aud1_client.get(f"/api/v1/audits/{CANONICAL_AUDIT_ID}/review").status_code == 200
    assert aud2_client.get(f"/api/v1/audits/{CANONICAL_AUDIT_ID}/review").status_code == 403

    # Reassign audit from auditor 1 to auditor 2 -> auditor 1 immediately loses access across ALL routes
    reass = admin_client.post(
        f"/api/v1/audits/{CANONICAL_AUDIT_ID}/reassign-auditor",
        json={"assigned_auditor_user_id": "usr_auditor_02", "reason": "Rebalancing workload"},
        headers=csrf_headers(admin_csrf),
    )
    assert reass.status_code == 200
    assert reass.json()["assigned_auditor_user_id"] == "usr_auditor_02"

    assert aud1_client.get(f"/api/v1/audits/{CANONICAL_AUDIT_ID}").status_code == 403
    assert aud1_client.get(f"/api/v1/audits/{CANONICAL_AUDIT_ID}/review").status_code == 403
    assert aud1_client.get(f"/api/v1/audits/{CANONICAL_AUDIT_ID}/history").status_code == 403
    assert aud1_client.get(f"/api/v1/evidence/{ev_id}/file").status_code == 403
    assert aud1_client.get(f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/{CANONICAL_RULE_ID}/finding").status_code == 403
    assert (
        aud1_client.post(
            f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/{CANONICAL_RULE_ID}/decision",
            json={"decision_type": "manual_decision", "final_outcome": "pass", "reason": "Stale"},
            headers=csrf_headers(aud1_csrf),
        ).status_code
        == 403
    )

    # New assigned auditor 2 immediately gains access
    assert aud2_client.get(f"/api/v1/audits/{CANONICAL_AUDIT_ID}").status_code == 200
    assert aud2_client.get(f"/api/v1/audits/{CANONICAL_AUDIT_ID}/review").status_code == 200
    assert aud2_client.get(f"/api/v1/evidence/{ev_id}/file").status_code == 200

    # Assign second outlet to dealer 2 and verify reference image authorization across roles
    engine = build_engine(settings)
    try:
        with session_scope(build_session_factory(engine)) as session:
            s22 = session.get(Outlet, "outlet_voltra_s22")
            assert s22 is not None
            s22.assigned_dealer_user_id = "usr_dealer_s22"
    finally:
        engine.dispose()

    # Upload a reference image on a draft checklist and test private headers
    c_draft = admin_client.post(
        "/api/v1/admin/checklists",
        json={"checklist_id": "chk_ref_rbac", "version": "1.0.0", "title": "Ref Check"},
        headers=csrf_headers(admin_csrf),
    )
    assert c_draft.status_code == 201
    r_add = admin_client.post(
        "/api/v1/admin/checklists/chk_ref_rbac/versions/1.0.0/rules",
        json={
            "rule_id": "rule_ref_1",
            "title": "Ref Rule",
            "category": "display",
            "criterion": "Match reference wall.",
            "required_view": "Front wall",
            "weight": 4,
            "severity": "major",
            "na_eligible": False,
            "reference_image_required": True,
            "display_order": 1,
        },
        headers=csrf_headers(admin_csrf),
    )
    assert r_add.status_code == 201
    ref_up = admin_client.post(
        "/api/v1/admin/checklists/chk_ref_rbac/versions/1.0.0/rules/rule_ref_1/reference-image",
        files={"file": ("ref.png", make_image_bytes("PNG"), "image/png")},
        headers=csrf_headers(admin_csrf),
    )
    assert ref_up.status_code == 201
    ref_id = ref_up.json()["reference_image_id"]

    # Unassigned dealer/auditor/anon cannot access unpublished reference image, admin can
    assert admin_client.get(f"/api/v1/reference-images/{ref_id}/file").status_code == 200
    assert TestClient(app).get(f"/api/v1/reference-images/{ref_id}/file").status_code == 401
    assert dealer1_client.get(f"/api/v1/reference-images/{ref_id}/file").status_code == 403

    # Publish & assign to canonical outlet -> dealer1 + aud2 get 200 with private headers, dealer2 still 403!
    assert admin_client.post(
        "/api/v1/admin/checklists/chk_ref_rbac/versions/1.0.0/publish",
        headers=csrf_headers(admin_csrf),
    ).status_code == 200
    new_aud = admin_client.post(
        "/api/v1/audits",
        json={
            "outlet_id": CANONICAL_OUTLET_ID,
            "checklist_id": "chk_ref_rbac",
            "checklist_version": "1.0.0",
            "assigned_auditor_user_id": "usr_auditor_02",
            "due_at": (datetime.now(timezone.utc) + timedelta(days=3)).isoformat().replace("+00:00", "Z"),
        },
        headers=csrf_headers(admin_csrf),
    )
    assert new_aud.status_code == 201

    d1_ref = dealer1_client.get(f"/api/v1/reference-images/{ref_id}/file")
    assert d1_ref.status_code == 200
    assert d1_ref.headers.get("cache-control") == "private, no-store"
    assert d1_ref.headers.get("x-content-type-options") == "nosniff"
    assert aud2_client.get(f"/api/v1/reference-images/{ref_id}/file").status_code == 200
    assert dealer2_client.get(f"/api/v1/reference-images/{ref_id}/file").status_code == 403
    assert aud1_client.get(f"/api/v1/reference-images/{ref_id}/file").status_code == 403
    app.state.engine.dispose()
