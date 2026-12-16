"""Batch 2 tests for dealer drafts, JPEG/PNG validation, 20-image cap, quality warning injection, and atomic concurrent submissions."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient
from sqlalchemy import select

from auditra.db import build_engine, build_session_factory, session_scope
from auditra.main import create_app
from auditra.models import AnalysisJob, Submission
from auditra.seed import (
    CANONICAL_AUDIT_ID,
    CANONICAL_AUDITOR_USER_ID,
    CANONICAL_DEALER_USER_ID,
    CANONICAL_OUTLET_ID,
    CANONICAL_RULE_ID,
)
from auditra.services.vision_boundary import QualityWarning, QualityWarningCode
from tests.b2_helpers import create_active_account, csrf_headers, login_client
from tests.pg_helpers import make_image_bytes, make_test_settings


def test_dealer_draft_persistence_replacement_quality_warnings_and_validation(
    pg_test_url: str, seeded_pg, tmp_path
) -> None:
    settings = make_test_settings(
        database_url=pg_test_url,
        storage_dir=tmp_path / "draft_b2_storage",
        environment="test",
    )
    create_active_account(
        settings,
        user_id=CANONICAL_DEALER_USER_ID,
        email="dealer.s17@voltra.example",
        full_name="Neha Kapoor",
        role="DEALER",
        password="DealerPassword123!",
    )
    # Deterministic quality warning double
    def _mock_assessor(_data: bytes, _media_type: str) -> list[QualityWarning]:
        return [
            QualityWarning(
                code=QualityWarningCode.BLURRY,
                guidance="Hold camera steady to sharpen counter edges.",
            )
        ]

    app = create_app(settings, quality_assessor=_mock_assessor)
    dealer_c = TestClient(app)
    csrf = login_client(dealer_c, email="dealer.s17@voltra.example", password="DealerPassword123!")

    # Reject WebP upload on Batch 2 endpoint (JPEG/PNG only)
    bad_webp = dealer_c.post(
        f"/api/v1/audits/{CANONICAL_AUDIT_ID}/evidence",
        data={"rule_id": CANONICAL_RULE_ID},
        files={"file": ("bad.webp", make_image_bytes("WEBP"), "image/webp")},
        headers=csrf_headers(csrf),
    )
    assert bad_webp.status_code == 415

    # Upload first valid JPEG and confirm quality_warnings propagate
    up1 = dealer_c.post(
        f"/api/v1/audits/{CANONICAL_AUDIT_ID}/evidence",
        data={"rule_id": CANONICAL_RULE_ID},
        files={"file": ("c1.jpg", make_image_bytes("JPEG"), "image/jpeg")},
        headers=csrf_headers(csrf),
    )
    assert up1.status_code == 201
    ev1 = up1.json()["evidence_id"]
    assert up1.json()["sha256_hex"]
    assert up1.json()["quality_warnings"][0]["code"] == "blurry"

    # Failed replacement keeps previous valid evidence in draft!
    bad_replace = dealer_c.post(
        f"/api/v1/audits/{CANONICAL_AUDIT_ID}/evidence",
        data={"rule_id": CANONICAL_RULE_ID, "replace_evidence_id": ev1},
        files={"file": ("corrupt.jpg", b"not-an-image", "image/jpeg")},
        headers=csrf_headers(csrf),
    )
    assert bad_replace.status_code == 400
    assert bad_replace.json()["error"]["code"] == "INVALID_IMAGE"
    draft_after_fail = dealer_c.get(f"/api/v1/audits/{CANONICAL_AUDIT_ID}/draft").json()
    assert draft_after_fail["rule_evidence_map"][CANONICAL_RULE_ID] == [ev1]

    # Successful replacement updates draft while preserving historical file in storage & DB
    up2 = dealer_c.post(
        f"/api/v1/audits/{CANONICAL_AUDIT_ID}/evidence",
        data={"rule_id": CANONICAL_RULE_ID, "replace_evidence_id": ev1},
        files={"file": ("c2.png", make_image_bytes("PNG"), "image/png")},
        headers=csrf_headers(csrf),
    )
    assert up2.status_code == 201
    ev2 = up2.json()["evidence_id"]
    draft_after_ok = dealer_c.get(f"/api/v1/audits/{CANONICAL_AUDIT_ID}/draft").json()
    assert draft_after_ok["rule_evidence_map"][CANONICAL_RULE_ID] == [ev2]
    assert dealer_c.get(f"/api/v1/evidence/{ev1}/file").status_code == 200
    assert dealer_c.get(f"/api/v1/evidence/{ev2}/file").status_code == 200

    # Reject non-eligible N/A on canonical rule (na_eligible=False)
    bad_na = dealer_c.put(
        f"/api/v1/audits/{CANONICAL_AUDIT_ID}/draft",
        json={
            "rule_evidence_map": {CANONICAL_RULE_ID: [ev2]},
            "na_requests": [{"rule_id": CANONICAL_RULE_ID, "reason": "Not applicable"}],
        },
        headers=csrf_headers(csrf),
    )
    assert bad_na.status_code == 422
    app.state.engine.dispose()

    # Draft recovery across app recreation (simulated API restart)
    app_restarted = create_app(settings)
    dealer_restarted = TestClient(app_restarted)
    login_client(dealer_restarted, email="dealer.s17@voltra.example", password="DealerPassword123!")
    recovered = dealer_restarted.get(f"/api/v1/audits/{CANONICAL_AUDIT_ID}/draft")
    assert recovered.status_code == 200
    assert recovered.json()["rule_evidence_map"][CANONICAL_RULE_ID] == [ev2]
    app_restarted.state.engine.dispose()


def test_atomic_submission_image_cap_idempotency_and_concurrent_submit_safety(
    pg_test_url: str, seeded_pg, tmp_path
) -> None:
    settings = make_test_settings(
        database_url=pg_test_url,
        storage_dir=tmp_path / "submit_conc_storage",
        environment="test",
    )
    create_active_account(
        settings,
        user_id=CANONICAL_DEALER_USER_ID,
        email="dealer.s17@voltra.example",
        full_name="Neha Kapoor",
        role="DEALER",
        password="DealerPassword123!",
    )
    app = create_app(settings)
    dealer_c = TestClient(app)
    csrf = login_client(dealer_c, email="dealer.s17@voltra.example", password="DealerPassword123!")

    # Upload 20 unique images cleanly, then 21st triggers 20-image cap (409 SUBMISSION_IMAGE_LIMIT_EXCEEDED)
    uploaded_ids: list[str] = []
    for idx in range(20):
        up = dealer_c.post(
            f"/api/v1/audits/{CANONICAL_AUDIT_ID}/evidence",
            data={"rule_id": CANONICAL_RULE_ID},
            files={"file": (f"p_{idx}.jpg", make_image_bytes("JPEG"), "image/jpeg")},
            headers=csrf_headers(csrf),
        )
        assert up.status_code == 201
        uploaded_ids.append(up.json()["evidence_id"])

    cap_upload = dealer_c.post(
        f"/api/v1/audits/{CANONICAL_AUDIT_ID}/evidence",
        data={"rule_id": CANONICAL_RULE_ID},
        files={"file": ("p_20.jpg", make_image_bytes("JPEG"), "image/jpeg")},
        headers=csrf_headers(csrf),
    )
    assert cap_upload.status_code == 409
    assert cap_upload.json()["error"]["code"] == "SUBMISSION_IMAGE_LIMIT_EXCEEDED"

    # Also confirm PUT /draft enforces 20-image cap even with synthetic extra evidence_id
    over_cap = dealer_c.put(
        f"/api/v1/audits/{CANONICAL_AUDIT_ID}/draft",
        json={
            "rule_evidence_map": {CANONICAL_RULE_ID: uploaded_ids + ["ev_extra_21"]},
            "na_requests": [],
        },
        headers=csrf_headers(csrf),
    )
    assert over_cap.status_code == 409
    assert over_cap.json()["error"]["code"] == "SUBMISSION_IMAGE_LIMIT_EXCEEDED"

    # Keep 2 valid unique images within cap
    ok_save = dealer_c.put(
        f"/api/v1/audits/{CANONICAL_AUDIT_ID}/draft",
        json={"rule_evidence_map": {CANONICAL_RULE_ID: uploaded_ids[:2]}, "na_requests": []},
        headers=csrf_headers(csrf),
    )
    assert ok_save.status_code == 200

    # Concurrent duplicate submissions with distinct idempotency keys: strictly ONE succeeds (202), others fail (409)
    def _submit(key: str) -> tuple[int, dict]:
        c = TestClient(app)
        tok = login_client(c, email="dealer.s17@voltra.example", password="DealerPassword123!")
        r = c.post(
            f"/api/v1/audits/{CANONICAL_AUDIT_ID}/submissions",
            json={"idempotency_key": key, "submission_type": "initial"},
            headers=csrf_headers(tok),
        )
        return r.status_code, r.json()

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(_submit, [f"conc_key_{i}" for i in range(4)]))

    status_codes = [code for code, _ in results]
    assert status_codes.count(202) == 1
    assert all(code in {202, 409} for code in status_codes)

    winner_payload = next(payload for code, payload in results if code == 202)
    winner_key = next(
        f"conc_key_{i}" for i, (code, _) in enumerate(results) if code == 202
    )

    # Idempotent replay with same key & submission_type returns 202 with exact same submission_id
    replay = dealer_c.post(
        f"/api/v1/audits/{CANONICAL_AUDIT_ID}/submissions",
        json={"idempotency_key": winner_key, "submission_type": "initial"},
        headers=csrf_headers(csrf),
    )
    assert replay.status_code == 202
    assert replay.json()["submission_id"] == winner_payload["submission_id"]

    # Reusing same idempotency_key with conflicting submission_type fails 409
    conflict = dealer_c.post(
        f"/api/v1/audits/{CANONICAL_AUDIT_ID}/submissions",
        json={"idempotency_key": winner_key, "submission_type": "retake"},
        headers=csrf_headers(csrf),
    )
    assert conflict.status_code == 409

    # Verify DB holds exactly 1 submitted package and 1 analysis job
    engine = build_engine(settings)
    try:
        with session_scope(build_session_factory(engine)) as session:
            subs = (
                session.execute(
                    select(Submission).where(Submission.audit_id == CANONICAL_AUDIT_ID)
                )
                .scalars()
                .all()
            )
            jobs = (
                session.execute(
                    select(AnalysisJob).where(AnalysisJob.audit_id == CANONICAL_AUDIT_ID)
                )
                .scalars()
                .all()
            )
            assert len(subs) == 1
            assert subs[0].status == "submitted"
            assert len(jobs) == 1
    finally:
        engine.dispose()
    app.state.engine.dispose()
