"""Integration tests for GET /api/v1/audits/{audit_id} and finding retrieval."""

from __future__ import annotations

from fastapi.testclient import TestClient

from auditra.api.dependencies import get_current_user_id
from auditra.main import create_app
from auditra.seed import (
    CANONICAL_AUDITOR_USER_ID,
    CANONICAL_AUDIT_ID,
    CANONICAL_DEALER_USER_ID,
    CANONICAL_RULE_ID,
)
from tests.pg_helpers import make_image_bytes


def test_dealer_and_auditor_retrieve_seeded_audit_matching_contract(seeded_pg) -> None:
    app = create_app(seeded_pg)
    for user_id in (CANONICAL_DEALER_USER_ID, CANONICAL_AUDITOR_USER_ID):
        app.dependency_overrides[get_current_user_id] = lambda uid=user_id: uid
        client = TestClient(app)

        resp = client.get(f"/api/v1/audits/{CANONICAL_AUDIT_ID}")

        assert resp.status_code == 200
        assert resp.json() == {
            "audit_id": "aud_2026_12_voltra_s17",
            "company": {
                "company_id": "comp_voltra",
                "name": "Voltra Electronics Retail",
            },
            "outlet": {
                "outlet_id": "outlet_voltra_s17",
                "name": "Voltra Electronics - Sector 17 Flagship",
                "city": "Chandigarh",
            },
            "checklist": {
                "checklist_id": "chk_retail_compliance",
                "version": "1.0.0",
            },
            "assigned_auditor": {
                "user_id": "usr_auditor_01",
                "display_name": "Rohan Kulkarni",
            },
            "status": "assigned",
            "due_at": "2026-12-18T18:00:00Z",
            "rules": [
                {
                    "rule_id": "rule_counter_unobstructed",
                    "title": "Counter Unobstructed",
                    "criterion": (
                        "The entire checkout and service counter surface and its direct "
                        "customer approach path must remain clear of boxes, promotional "
                        "standees, loose cables, and temporary clutter."
                    ),
                    "required_view": (
                        "Full checkout counter and unobstructed customer approach captured in one frame."
                    ),
                    "evidence_required": True,
                    "latest_evidence_id": None,
                }
            ],
        }


def test_finding_returns_404_before_upload_and_pending_after_upload(seeded_pg) -> None:
    app = create_app(seeded_pg)
    app.dependency_overrides[get_current_user_id] = lambda: CANONICAL_DEALER_USER_ID
    client = TestClient(app)

    before_resp = client.get(
        f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/{CANONICAL_RULE_ID}/finding"
    )
    assert before_resp.status_code == 404
    assert "No evidence has been uploaded" in before_resp.json()["detail"]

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
    app.dependency_overrides[get_current_user_id] = lambda: CANONICAL_DEALER_USER_ID
    client = TestClient(app)

    assert client.get("/api/v1/audits/aud_unknown").status_code == 404
    assert (
        client.get(
            f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/rule_unknown/finding"
        ).status_code
        == 404
    )
