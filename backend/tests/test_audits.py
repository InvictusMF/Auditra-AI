"""Integration tests for GET /api/v1/audits/{audit_id} and finding retrieval."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi.testclient import TestClient

from auditra.api.dependencies import get_current_user_id
from auditra.main import create_app
from auditra.seed import (
    CANONICAL_AUDITOR_USER_ID,
    CANONICAL_AUDIT_ID,
    CANONICAL_DEALER_USER_ID,
    CANONICAL_RULE_ID,
)
from auditra.services import audit_lifecycle
from tests.pg_helpers import make_image_bytes


def test_dealer_and_auditor_retrieve_seeded_audit_matching_contract(seeded_pg, monkeypatch) -> None:
    monkeypatch.setattr(
        audit_lifecycle,
        "utc_now",
        lambda: datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc),
    )
    app = create_app(seeded_pg)
    for user_id in (CANONICAL_DEALER_USER_ID, CANONICAL_AUDITOR_USER_ID):
        app.dependency_overrides[get_current_user_id] = lambda uid=user_id: uid
        client = TestClient(app)

        resp = client.get(f"/api/v1/audits/{CANONICAL_AUDIT_ID}")

        assert resp.status_code == 200
        body = resp.json()
        # Batch 2 canonical AuditDetailDto response shape (contracts/batch-2/examples/audit-detail.json)
        assert body["audit_id"] == "aud_2026_12_voltra_s17"
        assert body["outlet_id"] == "outlet_voltra_s17"
        assert body["outlet_code"] == "VOL-S17"
        assert body["outlet_name"] == "Voltra Electronics - Sector 17 Flagship"
        assert body["outlet_city"] == "Chandigarh"
        assert body["checklist_id"] == "chk_retail_compliance"
        assert body["checklist_version"] == "1.0.0"
        assert body["assigned_auditor_user_id"] == "usr_auditor_01"
        assert body["assigned_auditor_name"] == "Rohan Kulkarni"
        assert body["assigned_dealer_user_id"] == "usr_dealer_s17"
        assert body["status"] == "assigned"
        assert body["is_overdue"] is False
        assert body["due_at"] == "2026-12-18T18:00:00Z"
        assert len(body["rules"]) == 1
        rule = body["rules"][0]
        assert rule["rule_id"] == "rule_counter_unobstructed"
        assert rule["title"] == "Counter Unobstructed"
        assert (
            rule["criterion"]
            == "The entire checkout and service counter surface and its direct "
            "customer approach path must remain clear of boxes, promotional "
            "standees, loose cables, and temporary clutter."
        )
        assert (
            rule["required_view"]
            == "Full checkout counter and unobstructed customer approach captured in one frame."
        )
        assert rule["latest_evidence_id"] is None


def test_finding_returns_404_before_upload_and_pending_after_upload(seeded_pg) -> None:
    app = create_app(seeded_pg)
    client = TestClient(app)

    # Batch 2 RBAC denies DEALER access to raw advisory AI findings before review completion.
    app.dependency_overrides[get_current_user_id] = lambda: CANONICAL_DEALER_USER_ID
    assert (
        client.get(
            f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/{CANONICAL_RULE_ID}/finding"
        ).status_code
        == 403
    )

    app.dependency_overrides[get_current_user_id] = lambda: CANONICAL_AUDITOR_USER_ID
    before_resp = client.get(
        f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/{CANONICAL_RULE_ID}/finding"
    )
    assert before_resp.status_code == 404
    assert "No evidence has been uploaded" in before_resp.json()["detail"]

    app.dependency_overrides[get_current_user_id] = lambda: CANONICAL_DEALER_USER_ID
    jpeg_bytes = make_image_bytes("JPEG")
    upload_resp = client.post(
        f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/{CANONICAL_RULE_ID}/evidence",
        files={"file": ("counter.jpg", jpeg_bytes, "image/jpeg")},
    )
    assert upload_resp.status_code == 201
    evidence_id = upload_resp.json()["evidence_id"]

    # Audit latest_evidence_id updated
    audit_resp = client.get(f"/api/v1/audits/{CANONICAL_AUDIT_ID}")
    assert audit_resp.status_code == 200
    assert audit_resp.json()["rules"][0]["latest_evidence_id"] == evidence_id

    # Auditor sees persisted pending finding
    app.dependency_overrides[get_current_user_id] = lambda: CANONICAL_AUDITOR_USER_ID
    finding_resp = client.get(
        f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/{CANONICAL_RULE_ID}/finding"
    )
    assert finding_resp.status_code == 200
    body = finding_resp.json()
    assert body["finding_id"].startswith("fnd_")
    assert body["audit_id"] == CANONICAL_AUDIT_ID
    assert body["rule_id"] == CANONICAL_RULE_ID
    assert body["evidence_id"] == evidence_id
    assert body["processing_status"] == "pending"
    assert body["proposed_outcome"] is None
    assert body["observation"] == "Evidence accepted; analysis is pending."
    assert body["advisory_only"] is True


def test_unknown_audit_and_unknown_rule_return_404(seeded_pg) -> None:
    app = create_app(seeded_pg)
    app.dependency_overrides[get_current_user_id] = lambda: CANONICAL_AUDITOR_USER_ID
    client = TestClient(app)

    assert client.get("/api/v1/audits/aud_unknown").status_code == 404
    assert (
        client.get(
            f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/rule_unknown/finding"
        ).status_code
        == 404
    )


def test_audit_is_overdue_boundary_clock(seeded_pg, monkeypatch) -> None:
    app = create_app(seeded_pg)
    app.dependency_overrides[get_current_user_id] = lambda: CANONICAL_DEALER_USER_ID
    client = TestClient(app)

    for fake_now, expected in (
        (datetime(2026, 12, 18, 17, 59, 59, tzinfo=timezone.utc), False),
        (datetime(2026, 12, 18, 18, 0, 0, tzinfo=timezone.utc), False),
        (datetime(2026, 12, 18, 18, 0, 1, tzinfo=timezone.utc), True),
    ):
        monkeypatch.setattr(audit_lifecycle, "utc_now", lambda dt=fake_now: dt)
        resp = client.get(f"/api/v1/audits/{CANONICAL_AUDIT_ID}")
        assert resp.status_code == 200
        assert resp.json()["is_overdue"] is expected
