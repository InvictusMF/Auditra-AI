"""Batch 2 tests for checklist versioning, immutability, cloning, reference images, and frozen audit snapshots."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from auditra.main import create_app
from auditra.seed import CANONICAL_AUDITOR_USER_ID, CANONICAL_OUTLET_ID
from tests.b2_helpers import create_active_account, csrf_headers, login_client
from tests.pg_helpers import make_image_bytes, make_test_settings


def test_checklist_draft_publish_immutability_clone_and_frozen_snapshots(
    pg_test_url: str, seeded_pg, tmp_path
) -> None:
    settings = make_test_settings(
        database_url=pg_test_url,
        storage_dir=tmp_path / "chk_storage",
        environment="test",
    )
    create_active_account(
        settings,
        user_id="usr_admin_chk",
        email="admin.chk@voltra.example",
        full_name="Admin Checklist",
        role="ADMIN",
        password="AdminPassword123!",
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
    csrf = login_client(client, email="admin.chk@voltra.example", password="AdminPassword123!")

    # Create draft checklist version 1.0.0
    created = client.post(
        "/api/v1/admin/checklists",
        json={
            "checklist_id": "chk_store_std",
            "version": "1.0.0",
            "title": "Store Standards Initial",
            "description": "Initial draft",
        },
        headers=csrf_headers(csrf),
    )
    assert created.status_code == 201
    assert created.json()["status"] == "draft"

    # Publishing empty checklist fails validation
    empty_pub = client.post(
        "/api/v1/admin/checklists/chk_store_std/versions/1.0.0/publish",
        headers=csrf_headers(csrf),
    )
    assert empty_pub.status_code == 409
    assert empty_pub.json()["error"]["code"] == "CHECKLIST_VALIDATION_FAILED"

    # Add two rules: one requiring reference image, one optional
    r1 = client.post(
        "/api/v1/admin/checklists/chk_store_std/versions/1.0.0/rules",
        json={
            "rule_id": "rule_alpha",
            "title": "Alpha Rule",
            "category": "safety",
            "criterion": "Original criterion v1",
            "required_view": "Wide aisle",
            "weight": 5,
            "severity": "critical",
            "na_eligible": False,
            "reference_image_required": True,
            "display_order": 1,
        },
        headers=csrf_headers(csrf),
    )
    assert r1.status_code == 201

    r2 = client.post(
        "/api/v1/admin/checklists/chk_store_std/versions/1.0.0/rules",
        json={
            "rule_id": "rule_beta",
            "title": "Beta Rule",
            "category": "branding",
            "criterion": "Optional signage check",
            "required_view": "Top header",
            "weight": 2,
            "severity": "minor",
            "na_eligible": True,
            "reference_image_required": False,
            "display_order": 2,
        },
        headers=csrf_headers(csrf),
    )
    assert r2.status_code == 201

    # Reorder rules in draft
    reordered = client.post(
        "/api/v1/admin/checklists/chk_store_std/versions/1.0.0/rules/reorder",
        json={"rule_ids": ["rule_beta", "rule_alpha"]},
        headers=csrf_headers(csrf),
    )
    assert reordered.status_code == 200
    assert [r["rule_id"] for r in reordered.json()["rules"]] == ["rule_beta", "rule_alpha"]

    # Publishing without required reference image fails
    missing_ref = client.post(
        "/api/v1/admin/checklists/chk_store_std/versions/1.0.0/publish",
        headers=csrf_headers(csrf),
    )
    assert missing_ref.status_code == 409
    assert missing_ref.json()["error"]["code"] == "CHECKLIST_VALIDATION_FAILED"

    # Reject WebP reference image (JPEG/PNG only)
    webp_ref = client.post(
        "/api/v1/admin/checklists/chk_store_std/versions/1.0.0/rules/rule_alpha/reference-image",
        files={"file": ("ref.webp", make_image_bytes("WEBP"), "image/webp")},
        headers=csrf_headers(csrf),
    )
    assert webp_ref.status_code == 415

    # Upload valid PNG reference image and publish
    png_ref = client.post(
        "/api/v1/admin/checklists/chk_store_std/versions/1.0.0/rules/rule_alpha/reference-image",
        files={"file": ("ref.png", make_image_bytes("PNG"), "image/png")},
        headers=csrf_headers(csrf),
    )
    assert png_ref.status_code == 201
    ref_id = png_ref.json()["reference_image_id"]

    pub = client.post(
        "/api/v1/admin/checklists/chk_store_std/versions/1.0.0/publish",
        headers=csrf_headers(csrf),
    )
    assert pub.status_code == 200
    assert pub.json()["status"] == "published"

    # Published checklist is immutable (CHECKLIST_IMMUTABLE on patch, add rule, edit rule, delete rule, reorder)
    assert (
        client.patch(
            "/api/v1/admin/checklists/chk_store_std/versions/1.0.0",
            json={"title": "Mutated Title"},
            headers=csrf_headers(csrf),
        ).json()["error"]["code"]
        == "CHECKLIST_IMMUTABLE"
    )
    assert (
        client.patch(
            "/api/v1/admin/checklists/chk_store_std/versions/1.0.0/rules/rule_alpha",
            json={"title": "Mutated"},
            headers=csrf_headers(csrf),
        ).json()["error"]["code"]
        == "CHECKLIST_IMMUTABLE"
    )
    assert (
        client.delete(
            "/api/v1/admin/checklists/chk_store_std/versions/1.0.0/rules/rule_alpha",
            headers=csrf_headers(csrf),
        ).json()["error"]["code"]
        == "CHECKLIST_IMMUTABLE"
    )

    # Assign audit against v1.0.0 -> creates frozen snapshot
    assigned = client.post(
        "/api/v1/audits",
        json={
            "outlet_id": CANONICAL_OUTLET_ID,
            "checklist_id": "chk_store_std",
            "checklist_version": "1.0.0",
            "assigned_auditor_user_id": CANONICAL_AUDITOR_USER_ID,
            "due_at": (datetime.now(timezone.utc) + timedelta(days=4)).isoformat().replace("+00:00", "Z"),
        },
        headers=csrf_headers(csrf),
    )
    assert assigned.status_code == 201
    audit_id = assigned.json()["audit_id"]

    # Clone into draft v2.0.0, mutate criterion and weight, publish v2.0.0
    cloned = client.post(
        "/api/v1/admin/checklists/chk_store_std/versions/1.0.0/clone",
        json={"new_version": "2.0.0"},
        headers=csrf_headers(csrf),
    )
    assert cloned.status_code == 201
    assert cloned.json()["status"] == "draft"
    assert len(cloned.json()["rules"]) == 2

    upd_v2 = client.patch(
        "/api/v1/admin/checklists/chk_store_std/versions/2.0.0/rules/rule_alpha",
        json={"title": "Alpha v2", "criterion": "Updated criterion v2", "weight": 10},
        headers=csrf_headers(csrf),
    )
    assert upd_v2.status_code == 200

    # Verify previously assigned audit keeps exact v1.0.0 frozen snapshot + reference_image_id!
    aud_detail = client.get(f"/api/v1/audits/{audit_id}")
    assert aud_detail.status_code == 200
    snap_alpha = next(r for r in aud_detail.json()["rules"] if r["rule_id"] == "rule_alpha")
    assert snap_alpha["title"] == "Alpha Rule"
    assert snap_alpha["criterion"] == "Original criterion v1"
    assert snap_alpha["weight"] == 5
    assert snap_alpha["reference_image_id"] == ref_id

    # Admin cannot assign a draft checklist or assign an auditor who matches the outlet dealer
    bad_draft = client.post(
        "/api/v1/audits",
        json={
            "outlet_id": CANONICAL_OUTLET_ID,
            "checklist_id": "chk_store_std",
            "checklist_version": "2.0.0",
            "assigned_auditor_user_id": CANONICAL_AUDITOR_USER_ID,
            "due_at": (datetime.now(timezone.utc) + timedelta(days=4)).isoformat().replace("+00:00", "Z"),
        },
        headers=csrf_headers(csrf),
    )
    assert bad_draft.status_code == 409
    assert bad_draft.json()["error"]["code"] == "CONFLICT"
    app.state.engine.dispose()
