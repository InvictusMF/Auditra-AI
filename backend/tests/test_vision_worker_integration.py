"""End-to-end integration tests wiring Batch 2 worker, upload quality checks, and canonical vision contracts."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from io import BytesIO
import json
from types import SimpleNamespace

from fastapi.testclient import TestClient
import httpx
from PIL import Image, ImageDraw
from sqlalchemy import select, update

from auditra.db import build_engine, build_session_factory, session_scope
from auditra.main import create_app
from auditra.models import AnalysisFinding, AnalysisJob, AuditRule, SubmissionEvidence
from auditra.seed import (
    CANONICAL_AUDIT_ID,
    CANONICAL_AUDITOR_USER_ID,
    CANONICAL_DEALER_USER_ID,
    CANONICAL_OUTLET_ID,
    CANONICAL_RULE_ID,
)
from auditra.services import vision_boundary
from auditra.services.jobs import (
    _build_job_input,
    _validate_job_result,
    claim_next_job,
    execute_claimed_job,
    process_one_job,
)
from auditra.vision import contracts as vision_contracts
from auditra.vision.gemini import GeminiVisionAnalyzer
from auditra.vision.service import VisionAnalysisService
from auditra.worker import AnalysisWorker
from tests.b2_helpers import create_active_account, csrf_headers, login_client
from tests.pg_helpers import make_test_settings


def _make_clean_sharp_bytes(fmt: str = "JPEG", size: tuple[int, int] = (800, 600)) -> bytes:
    """Create a bright, sharp checkerboard image that triggers zero quality warnings."""
    img = Image.new("RGB", size, (180, 185, 190))
    draw = ImageDraw.Draw(img)
    for y in range(0, size[1], 32):
        for x in range(0, size[0], 32):
            if ((x // 32) + (y // 32)) % 2 == 0:
                draw.rectangle([x, y, x + 31, y + 31], fill=(120, 125, 130))
            else:
                draw.rectangle([x, y, x + 31, y + 31], fill=(210, 215, 220))
    buf = BytesIO()
    if fmt == "JPEG":
        img.save(buf, format="JPEG", quality=95)
    else:
        img.save(buf, format=fmt)
    return buf.getvalue()


def _make_dark_low_res_bytes(fmt: str = "JPEG", size: tuple[int, int] = (160, 120)) -> bytes:
    """Create a low-resolution, dark image that triggers low_resolution and too_dark warnings."""
    img = Image.new("RGB", size, (12, 12, 12))
    buf = BytesIO()
    if fmt == "JPEG":
        img.save(buf, format="JPEG", quality=90)
    else:
        img.save(buf, format=fmt)
    return buf.getvalue()


def _make_fake_gemini_client_factory(calls: list[dict], response_fn):
    class _FakeInteractions:
        def create(self, **kwargs):
            calls.append(kwargs)
            return response_fn(kwargs)

    class _FakeClient:
        def __init__(self, **_kwargs):
            self.interactions = _FakeInteractions()

    return _FakeClient


def test_canonical_vision_contract_types_are_shared_across_worker_and_vision() -> None:
    assert vision_boundary.AnalysisJobInput is vision_contracts.AnalysisJobInput
    assert vision_boundary.AnalysisJobResult is vision_contracts.AnalysisJobResult
    assert vision_boundary.ProposedFindingV2 is vision_contracts.ProposedFindingV2
    assert vision_boundary.BoundingRegion is vision_contracts.BoundingRegion
    assert vision_boundary.QualityWarning is vision_contracts.QualityWarning
    assert vision_boundary.QualityWarningCode is vision_contracts.QualityWarningCode
    assert vision_boundary.EvidenceInput is vision_contracts.EvidenceInput
    assert vision_boundary.ReferenceImageInput is vision_contracts.ReferenceImageInput
    assert vision_boundary.TokenUsage is vision_contracts.TokenUsage


def test_worker_build_input_and_real_vision_service_roundtrip(
    pg_test_url: str, seeded_pg, tmp_path
) -> None:
    settings = make_test_settings(
        database_url=pg_test_url,
        storage_dir=tmp_path / "roundtrip_storage",
        environment="test",
    ).model_copy(update={"gemini_api_key": "dummy-test-key"})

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
    csrf = login_client(
        dealer_c, email="dealer.s17@voltra.example", password="DealerPassword123!"
    )
    up = dealer_c.post(
        f"/api/v1/audits/{CANONICAL_AUDIT_ID}/evidence",
        data={"rule_id": CANONICAL_RULE_ID},
        files={"file": ("counter.jpg", _make_clean_sharp_bytes("JPEG"), "image/jpeg")},
        headers=csrf_headers(csrf),
    )
    assert up.status_code == 201
    assert up.json()["quality_warnings"] == []
    ev_id = up.json()["evidence_id"]

    sub = dealer_c.post(
        f"/api/v1/audits/{CANONICAL_AUDIT_ID}/submissions",
        json={"idempotency_key": "idem_roundtrip_1", "submission_type": "initial"},
        headers=csrf_headers(csrf),
    )
    assert sub.status_code == 202

    engine = build_engine(settings)
    sf = build_session_factory(engine)
    try:
        claimed = claim_next_job(sf, lease_seconds=60)
        assert claimed is not None

        with session_scope(sf) as session:
            job_input, authorized_ids, upload_warnings = _build_job_input(
                session,
                claimed=claimed,
                storage=app.state.storage_backend,
                settings=settings,
            )

        assert isinstance(job_input, vision_contracts.AnalysisJobInput)
        assert job_input.reference_image_required is False

        calls: list[dict] = []
        fake_client = _make_fake_gemini_client_factory(
            calls,
            lambda _kw: SimpleNamespace(
                status="completed",
                usage=SimpleNamespace(
                    total_input_tokens=200,
                    total_output_tokens=145,
                    total_tokens=345,
                ),
                output_text=json.dumps(
                    {
                        "proposed_outcome": "fail",
                        "observation": "Cardboard box blocks customer approach path.",
                        "evidence_ids": [ev_id],
                        "target_visibility": "visible_violation",
                        "bounding_regions": [
                            {
                                "evidence_id": ev_id,
                                "label": "Cardboard box",
                                "x_min": 0.1,
                                "y_min": 0.2,
                                "x_max": 0.5,
                                "y_max": 0.8,
                                "object_present": True,
                                "visibility": "visible",
                            }
                        ],
                    }
                ),
            ),
        )()

        service = VisionAnalysisService(
            settings=settings,
            analyzer=GeminiVisionAnalyzer(settings=settings, client=fake_client),
            max_image_pixels=settings.max_image_pixels,
        )
        result = service.analyze_job(job_input)
        assert isinstance(result, vision_contracts.AnalysisJobResult)
        assert result.token_usage is not None
        assert result.token_usage.total_token_count == 345
        assert len(calls) == 1
        assert calls[0]["automatic_continuation"] is False

        (
            proc_status,
            outcome,
            observation,
            final_ev_ids,
            regions,
            _warnings,
            _m,
            _p,
            _fid,
            err,
            retryable,
        ) = _validate_job_result(
            result,
            claimed=claimed,
            authorized_evidence_ids=set(authorized_ids),
            upload_warnings=upload_warnings,
        )
        assert proc_status == vision_contracts.ProcessingStatus.COMPLETED
        assert outcome == vision_contracts.ProposedOutcome.FAIL
        assert "Cardboard box" in observation
        assert final_ev_ids == [ev_id]
        assert err is None
        assert retryable is False
        assert len(regions) == 1
        assert regions[0]["evidence_id"] == ev_id
    finally:
        engine.dispose()
        app.state.engine.dispose()


def test_default_upload_quality_assessor_warns_clean_and_corrupt_without_gemini(
    pg_test_url: str, seeded_pg, tmp_path, monkeypatch
) -> None:
    def _forbid_gemini(*_args, **_kwargs):
        raise AssertionError("Gemini must never be called during evidence upload")

    monkeypatch.setattr("auditra.vision.gemini.genai.Client", _forbid_gemini)

    settings = make_test_settings(
        database_url=pg_test_url,
        storage_dir=tmp_path / "quality_default_storage",
        environment="test",
    ).model_copy(update={"gemini_api_key": "dummy-never-used-on-upload"})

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
    csrf = login_client(
        dealer_c, email="dealer.s17@voltra.example", password="DealerPassword123!"
    )

    # Low-quality JPEG + PNG warn without blocking upload and restore on draft refresh
    for filename, payload, media in (
        ("dark_small.jpg", _make_dark_low_res_bytes("JPEG"), "image/jpeg"),
        ("dark_small.png", _make_dark_low_res_bytes("PNG"), "image/png"),
    ):
        resp = dealer_c.post(
            f"/api/v1/audits/{CANONICAL_AUDIT_ID}/evidence",
            data={"rule_id": CANONICAL_RULE_ID},
            files={"file": (filename, payload, media)},
            headers=csrf_headers(csrf),
        )
        assert resp.status_code == 201
        codes = {w["code"] for w in resp.json()["quality_warnings"]}
        assert {"low_resolution", "too_dark"}.issubset(codes)
        assert all(w["severity"] == "warning" and w["guidance"] for w in resp.json()["quality_warnings"])

    # Clean sharp photo produces zero warnings
    clean_resp = dealer_c.post(
        f"/api/v1/audits/{CANONICAL_AUDIT_ID}/evidence",
        data={"rule_id": CANONICAL_RULE_ID},
        files={"file": ("clean.png", _make_clean_sharp_bytes("PNG"), "image/png")},
        headers=csrf_headers(csrf),
    )
    assert clean_resp.status_code == 201
    assert clean_resp.json()["quality_warnings"] == []

    # Corrupt payload fails safely without orphaned storage writes
    before_files = list((tmp_path / "quality_default_storage").rglob("*"))
    corrupt = dealer_c.post(
        f"/api/v1/audits/{CANONICAL_AUDIT_ID}/evidence",
        data={"rule_id": CANONICAL_RULE_ID},
        files={"file": ("corrupt.jpg", b"not-a-valid-jpeg", "image/jpeg")},
        headers=csrf_headers(csrf),
    )
    assert corrupt.status_code == 400
    assert corrupt.json()["error"]["code"] == "INVALID_IMAGE"
    after_files = list((tmp_path / "quality_default_storage").rglob("*"))
    assert len(before_files) == len(after_files)

    draft = dealer_c.get(f"/api/v1/audits/{CANONICAL_AUDIT_ID}/draft")
    assert draft.status_code == 200
    items_by_name = {item["original_filename"]: item for item in draft.json()["evidence_items"]}
    assert {"low_resolution", "too_dark"}.issubset(
        {w["code"] for w in items_by_name["dark_small.jpg"]["quality_warnings"]}
    )
    assert items_by_name["clean.png"]["quality_warnings"] == []

    app.state.engine.dispose()


def test_multirule_manifest_isolation_references_missing_sign_and_mixed_scene_end_to_end(
    pg_test_url: str, seeded_pg, tmp_path, monkeypatch
) -> None:
    settings = make_test_settings(
        database_url=pg_test_url,
        storage_dir=tmp_path / "multirule_e2e_storage",
        environment="test",
    ).model_copy(update={"gemini_api_key": "dummy-worker-key"})

    create_active_account(
        settings,
        user_id="usr_admin_int",
        email="admin.int@voltra.example",
        full_name="Admin Integration",
        role="ADMIN",
        password="AdminPassword123!",
    )
    create_active_account(
        settings,
        user_id=CANONICAL_DEALER_USER_ID,
        email="dealer.s17@voltra.example",
        full_name="Neha Kapoor",
        role="DEALER",
        password="DealerPassword123!",
    )
    create_active_account(
        settings,
        user_id=CANONICAL_AUDITOR_USER_ID,
        email="auditor@voltra.example",
        full_name="Rohan Kulkarni",
        role="AUDITOR",
        password="AuditorPassword123!",
    )
    app = create_app(settings)
    admin_c = TestClient(app)
    dealer_c = TestClient(app)
    auditor_c = TestClient(app)
    admin_csrf = login_client(
        admin_c, email="admin.int@voltra.example", password="AdminPassword123!"
    )
    dealer_csrf = login_client(
        dealer_c, email="dealer.s17@voltra.example", password="DealerPassword123!"
    )
    auditor_csrf = login_client(
        auditor_c, email="auditor@voltra.example", password="AuditorPassword123!"
    )

    # Create a 3-rule checklist:
    # 1) rule_promo_signage_visible (no ref -> missing-sign suppression check)
    # 2) rule_counter_unobstructed (optional ref attached -> mixed-scene check)
    # 3) rule_reference_display_match (required ref attached -> ref propagation check)
    assert (
        admin_c.post(
            "/api/v1/admin/checklists",
            json={
                "checklist_id": "chk_b2_int",
                "version": "1.0.0",
                "title": "Integration Checklist",
            },
            headers=csrf_headers(admin_csrf),
        ).status_code
        == 201
    )
    rules_spec = [
        ("rule_promo_signage_visible", "brand_merchandising", False, 1),
        ("rule_counter_unobstructed", "store_operations", False, 2),
        ("rule_reference_display_match", "visual_merchandising", True, 3),
    ]
    for rid, cat, req_ref, order in rules_spec:
        assert (
            admin_c.post(
                "/api/v1/admin/checklists/chk_b2_int/versions/1.0.0/rules",
                json={
                    "rule_id": rid,
                    "title": rid,
                    "category": cat,
                    "criterion": f"Criterion for {rid}",
                    "required_view": f"View for {rid}",
                    "weight": 5,
                    "severity": "major",
                    "na_eligible": False,
                    "reference_image_required": req_ref,
                    "display_order": order,
                },
                headers=csrf_headers(admin_csrf),
            ).status_code
            == 201
        )

    # Attach optional reference to rule_counter_unobstructed and mandatory reference to rule_reference_display_match
    for rid in ("rule_counter_unobstructed", "rule_reference_display_match"):
        ref_up = admin_c.post(
            f"/api/v1/admin/checklists/chk_b2_int/versions/1.0.0/rules/{rid}/reference-image",
            files={"file": (f"{rid}_ref.png", _make_clean_sharp_bytes("PNG"), "image/png")},
            headers=csrf_headers(admin_csrf),
        )
        assert ref_up.status_code in (200, 201)

    assert (
        admin_c.post(
            "/api/v1/admin/checklists/chk_b2_int/versions/1.0.0/publish",
            headers=csrf_headers(admin_csrf),
        ).status_code
        == 200
    )

    due = (datetime.now(timezone.utc) + timedelta(days=3)).isoformat().replace("+00:00", "Z")
    audit_id = admin_c.post(
        "/api/v1/audits",
        json={
            "outlet_id": CANONICAL_OUTLET_ID,
            "checklist_id": "chk_b2_int",
            "checklist_version": "1.0.0",
            "assigned_auditor_user_id": CANONICAL_AUDITOR_USER_ID,
            "due_at": due,
        },
        headers=csrf_headers(admin_csrf),
    ).json()["audit_id"]

    ev_ids: dict[str, str] = {}
    for rid, _, _, _ in rules_spec:
        up = dealer_c.post(
            f"/api/v1/audits/{audit_id}/evidence",
            data={"rule_id": rid},
            files={"file": (f"{rid}.jpg", _make_clean_sharp_bytes("JPEG"), "image/jpeg")},
            headers=csrf_headers(dealer_csrf),
        )
        assert up.status_code == 201
        ev_ids[rid] = up.json()["evidence_id"]

    # Submit + idempotent replay
    sub1 = dealer_c.post(
        f"/api/v1/audits/{audit_id}/submissions",
        json={"idempotency_key": "idem_b2_int_1", "submission_type": "initial"},
        headers=csrf_headers(dealer_csrf),
    )
    assert sub1.status_code == 202
    assert len(sub1.json()["analysis_job_ids"]) == 3
    sub_replay = dealer_c.post(
        f"/api/v1/audits/{audit_id}/submissions",
        json={"idempotency_key": "idem_b2_int_1", "submission_type": "initial"},
        headers=csrf_headers(dealer_csrf),
    )
    assert sub_replay.status_code == 202
    assert sub_replay.json()["submission_id"] == sub1.json()["submission_id"]
    assert set(sub_replay.json()["analysis_job_ids"]) == set(
        sub1.json()["analysis_job_ids"]
    )

    # Dealer cannot access /review or /finding
    assert dealer_c.get(f"/api/v1/audits/{audit_id}/review").status_code == 403
    assert (
        dealer_c.get(
            f"/api/v1/audits/{audit_id}/rules/rule_promo_signage_visible/finding"
        ).status_code
        == 403
    )

    calls: list[dict] = []
    expected_sign_ev_id_holder = [ev_ids["rule_promo_signage_visible"]]

    def _dispatch_gemini_response(kwargs: dict):
        prompt_text = kwargs["input"][0]["text"]
        image_parts = [p for p in kwargs["input"] if p.get("type") == "image"]
        if "rule_promo_signage_visible" in prompt_text:
            # Verify manifest isolation: unrelated evidence IDs must not appear in prompt
            expected_sign_ev_id = expected_sign_ev_id_holder[0]
            assert expected_sign_ev_id in prompt_text
            assert ev_ids["rule_counter_unobstructed"] not in prompt_text
            assert len(image_parts) == 1
            return SimpleNamespace(
                status="completed",
                usage=SimpleNamespace(
                    total_input_tokens=200,
                    total_output_tokens=145,
                    total_tokens=345,
                ),
                output_text=json.dumps(
                    {
                        "proposed_outcome": "fail",
                        "observation": "No promotional sign is present anywhere on the empty wall.",
                        "evidence_ids": [expected_sign_ev_id],
                        "bounding_regions": [
                            {
                                "evidence_id": expected_sign_ev_id,
                                "label": "Missing sign",
                                "x_min": 0.1,
                                "y_min": 0.1,
                                "x_max": 0.5,
                                "y_max": 0.5,
                            }
                        ],
                    }
                ),
            )
        if "rule_counter_unobstructed" in prompt_text:
            # Optional reference image + 1 evidence image
            assert len(image_parts) == 2
            return SimpleNamespace(
                status="completed",
                usage=SimpleNamespace(
                    total_input_tokens=210,
                    total_output_tokens=90,
                    total_tokens=300,
                ),
                output_text=json.dumps(
                    {
                        "proposed_outcome": "fail",
                        "observation": "Promotional signage is missing from the back wall, while stacked boxes block the counter.",
                        "evidence_ids": [ev_ids["rule_counter_unobstructed"]],
                        "bounding_regions": [
                            {
                                "evidence_id": ev_ids["rule_counter_unobstructed"],
                                "label": "Missing sign",
                                "x_min": 0.1,
                                "y_min": 0.1,
                                "x_max": 0.4,
                                "y_max": 0.4,
                            },
                            {
                                "evidence_id": ev_ids["rule_counter_unobstructed"],
                                "label": "stacked_boxes",
                                "x_min": 0.5,
                                "y_min": 0.4,
                                "x_max": 0.9,
                                "y_max": 0.9,
                            },
                        ],
                    }
                ),
            )
        # rule_reference_display_match: mandatory reference image + 1 evidence image
        assert len(image_parts) == 2
        assert "APPROVED REFERENCE" in prompt_text
        return SimpleNamespace(
            status="completed",
            output_text=json.dumps(
                {
                    "proposed_outcome": "pass",
                    "observation": "Display matches the approved reference photograph.",
                    "evidence_ids": [ev_ids["rule_reference_display_match"]],
                    "target_visibility": "visible_compliant",
                    "bounding_regions": [],
                }
            ),
        )

    client_init_count = 0
    base_client_cls = _make_fake_gemini_client_factory(calls, _dispatch_gemini_response)

    class _CountingClient(base_client_cls):  # type: ignore[misc,valid-type]
        def __init__(self, **kwargs):
            nonlocal client_init_count
            client_init_count += 1
            super().__init__(**kwargs)

    monkeypatch.setattr("auditra.vision.gemini.genai.Client", _CountingClient)

    engine = build_engine(settings)
    sf = build_session_factory(engine)
    try:
        worker = AnalysisWorker(
            session_factory=sf,
            storage=app.state.storage_backend,
            settings=settings,
        )
        assert worker.run(max_iterations=1) == 3
        assert len(calls) == 3
        assert client_init_count == 1

        # Admin has read-only access on /review and /finding
        admin_review = admin_c.get(f"/api/v1/audits/{audit_id}/review")
        assert admin_review.status_code == 200
        assert (
            admin_c.post(
                f"/api/v1/audits/{audit_id}/rules/rule_promo_signage_visible/decision",
                json={"decision_type": "confirm_ai", "reason": "Admin forbidden"},
                headers=csrf_headers(admin_csrf),
            ).status_code
            == 403
        )

        # Auditor reads /review and verifies missing-sign suppression, mixed-scene preservation, and advisory_only
        review_resp = auditor_c.get(f"/api/v1/audits/{audit_id}/review")
        assert review_resp.status_code == 200
        rules_by_id = {r["rule"]["rule_id"]: r for r in review_resp.json()["rules"]}

        sign_finding = rules_by_id["rule_promo_signage_visible"]["finding"]
        assert sign_finding["processing_status"] == "completed"
        assert sign_finding["proposed_outcome"] == "fail"
        assert sign_finding["observation"] == "No promotional sign is present anywhere on the empty wall."
        assert sign_finding["bounding_regions"] == []
        assert sign_finding["advisory_only"] is True

        counter_finding = rules_by_id["rule_counter_unobstructed"]["finding"]
        assert counter_finding["proposed_outcome"] == "fail"
        assert [r["label"] for r in counter_finding["bounding_regions"]] == ["stacked_boxes"]

        ref_finding = rules_by_id["rule_reference_display_match"]["finding"]
        assert ref_finding["proposed_outcome"] == "pass"

        # Single-rule finding endpoint returns the exact same finding DTO
        f_resp = auditor_c.get(
            f"/api/v1/audits/{audit_id}/rules/rule_counter_unobstructed/finding"
        )
        assert f_resp.status_code == 200
        assert [r["label"] for r in f_resp.json()["bounding_regions"]] == ["stacked_boxes"]

        # Request retake ONLY for rule_promo_signage_visible while deciding the other two rules
        assert (
            auditor_c.post(
                f"/api/v1/audits/{audit_id}/rules/rule_counter_unobstructed/decision",
                json={
                    "decision_type": "confirm_ai",
                    "final_outcome": "fail",
                    "reason": "Boxes visibly block the counter.",
                    "linked_evidence_ids": [ev_ids["rule_counter_unobstructed"]],
                },
                headers=csrf_headers(auditor_csrf),
            ).status_code
            == 200
        )
        assert (
            auditor_c.post(
                f"/api/v1/audits/{audit_id}/rules/rule_reference_display_match/decision",
                json={
                    "decision_type": "confirm_ai",
                    "final_outcome": "pass",
                    "reason": "Matches reference.",
                    "linked_evidence_ids": [ev_ids["rule_reference_display_match"]],
                },
                headers=csrf_headers(auditor_csrf),
            ).status_code
            == 200
        )
        retake_due = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat().replace("+00:00", "Z")
        assert (
            auditor_c.post(
                f"/api/v1/audits/{audit_id}/rules/rule_promo_signage_visible/decision",
                json={
                    "decision_type": "request_retake",
                    "reason": "Re-capture signage wall after mounting.",
                    "linked_evidence_ids": [ev_ids["rule_promo_signage_visible"]],
                    "retake_due_at": retake_due,
                },
                headers=csrf_headers(auditor_csrf),
            ).status_code
            == 200
        )

        # Dealer cannot see unapproved decisions before review_completed
        dealer_mid = dealer_c.get(f"/api/v1/audits/{audit_id}").json()
        assert dealer_mid["approved_outcomes"] == []
        assert dealer_mid["summary_note"] is None

        # Dealer uploads and submits retake ONLY for rule_promo_signage_visible (v2)
        ev_sign_v2 = dealer_c.post(
            f"/api/v1/audits/{audit_id}/evidence",
            data={"rule_id": "rule_promo_signage_visible"},
            files={"file": ("sign_v2.jpg", _make_clean_sharp_bytes("JPEG"), "image/jpeg")},
            headers=csrf_headers(dealer_csrf),
        ).json()["evidence_id"]
        expected_sign_ev_id_holder[0] = ev_sign_v2
        sub_v2 = dealer_c.post(
            f"/api/v1/audits/{audit_id}/submissions",
            json={"idempotency_key": "idem_b2_int_v2", "submission_type": "retake"},
            headers=csrf_headers(dealer_csrf),
        )
        assert sub_v2.status_code == 202
        assert sub_v2.json()["submission_version"] == 2
        assert len(sub_v2.json()["analysis_job_ids"]) == 1

        # Simulate stale v1 claim rejected after lease expiry/reclaim
        v2_job_id = sub_v2.json()["analysis_job_ids"][0]
        stale_claim = claim_next_job(sf, lease_seconds=60)
        assert stale_claim is not None and stale_claim.job_id == v2_job_id
        with session_scope(sf) as session:
            session.execute(
                update(AnalysisJob)
                .where(AnalysisJob.job_id == v2_job_id)
                .values(lease_expires_at=datetime.now(timezone.utc) - timedelta(seconds=5))
            )

        # Fresh worker reclaims v2 job and completes it
        assert (
            process_one_job(
                sf,
                storage=app.state.storage_backend,
                settings=settings,
            )
            == "completed"
        )
        # Stale worker finishing late MUST be fenced and cannot overwrite the completed v2 finding
        assert (
            execute_claimed_job(
                sf,
                stale_claim,
                storage=app.state.storage_backend,
                analyzer=VisionAnalysisService(
                    settings=settings,
                    analyzer=GeminiVisionAnalyzer(
                        settings=settings,
                        client=_make_fake_gemini_client_factory(
                            [],
                            lambda _kw: SimpleNamespace(
                                status="completed",
                                output_text=json.dumps(
                                    {
                                        "proposed_outcome": "fail",
                                        "observation": "Stale late failure.",
                                        "evidence_ids": [ev_sign_v2],
                                        "bounding_regions": [],
                                    }
                                ),
                            ),
                        )(),
                    ),
                ),
                settings=settings,
            )
            == "stale"
        )

        # Verify historical v1 evidence and unaffected decisions are preserved
        review_v2 = auditor_c.get(f"/api/v1/audits/{audit_id}/review").json()
        r_map_v2 = {r["rule"]["rule_id"]: r for r in review_v2["rules"]}
        assert r_map_v2["rule_promo_signage_visible"]["current_submission_version"] == 2
        assert [e["evidence_id"] for e in r_map_v2["rule_promo_signage_visible"]["historical_evidence"]] == [
            ev_ids["rule_promo_signage_visible"]
        ]
        assert r_map_v2["rule_counter_unobstructed"]["current_decision"]["final_outcome"] == "fail"
        assert r_map_v2["rule_reference_display_match"]["current_decision"]["final_outcome"] == "pass"

        # Complete review and confirm dealer sees approved_outcomes & summary_note
        assert (
            auditor_c.post(
                f"/api/v1/audits/{audit_id}/rules/rule_promo_signage_visible/decision",
                json={
                    "decision_type": "manual_decision",
                    "final_outcome": "pass",
                    "reason": "Signage mounted cleanly in retake.",
                    "linked_evidence_ids": [ev_sign_v2],
                },
                headers=csrf_headers(auditor_csrf),
            ).status_code
            == 200
        )
        assert (
            auditor_c.post(
                f"/api/v1/audits/{audit_id}/complete-review",
                json={"summary_note": "Audit completed after signage retake."},
                headers=csrf_headers(auditor_csrf),
            ).status_code
            == 200
        )
        dealer_done = dealer_c.get(f"/api/v1/audits/{audit_id}").json()
        assert dealer_done["status"] == "review_completed"
        assert dealer_done["summary_note"] == "Audit completed after signage retake."
        assert len(dealer_done["approved_outcomes"]) == 3
    finally:
        engine.dispose()
        app.state.engine.dispose()


def test_worker_error_taxonomy_missing_reference_and_prep_error_isolation(
    pg_test_url: str, seeded_pg, tmp_path, monkeypatch
) -> None:
    settings = make_test_settings(
        database_url=pg_test_url,
        storage_dir=tmp_path / "errors_storage",
        environment="test",
    ).model_copy(
        update={
            "gemini_api_key": None,
            "worker_retry_backoff_seconds": 0,
            "worker_max_attempts": 3,
        }
    )
    create_active_account(
        settings,
        user_id="usr_admin_err",
        email="admin.err@voltra.example",
        full_name="Admin Err",
        role="ADMIN",
        password="AdminPassword123!",
    )
    create_active_account(
        settings,
        user_id=CANONICAL_DEALER_USER_ID,
        email="dealer.s17@voltra.example",
        full_name="Neha Kapoor",
        role="DEALER",
        password="DealerPassword123!",
    )
    create_active_account(
        settings,
        user_id=CANONICAL_AUDITOR_USER_ID,
        email="auditor@voltra.example",
        full_name="Rohan Kulkarni",
        role="AUDITOR",
        password="AuditorPassword123!",
    )
    app = create_app(settings)
    dealer_c = TestClient(app)
    auditor_c = TestClient(app)
    dealer_csrf = login_client(
        dealer_c, email="dealer.s17@voltra.example", password="DealerPassword123!"
    )
    auditor_csrf = login_client(
        auditor_c, email="auditor@voltra.example", password="AuditorPassword123!"
    )

    up = dealer_c.post(
        f"/api/v1/audits/{CANONICAL_AUDIT_ID}/evidence",
        data={"rule_id": CANONICAL_RULE_ID},
        files={"file": ("c.jpg", _make_clean_sharp_bytes("JPEG"), "image/jpeg")},
        headers=csrf_headers(dealer_csrf),
    )
    assert up.status_code == 201
    ev_id = up.json()["evidence_id"]
    sub = dealer_c.post(
        f"/api/v1/audits/{CANONICAL_AUDIT_ID}/submissions",
        json={"idempotency_key": "idem_err_1", "submission_type": "initial"},
        headers=csrf_headers(dealer_csrf),
    )
    assert sub.status_code == 202
    job_id = sub.json()["analysis_job_ids"][0]

    engine = build_engine(settings)
    sf = build_session_factory(engine)
    try:
        # 1. Missing credentials -> provider_unavailable (non-retryable) and manual review remains available
        assert (
            process_one_job(
                sf,
                storage=app.state.storage_backend,
                settings=settings,
            )
            == "provider_unavailable"
        )
        with session_scope(sf) as session:
            j = session.get(AnalysisJob, job_id)
            assert j is not None and j.error_code == "missing_credentials" and j.retryable is False

        # Auditor can decide manually while AI is provider_unavailable
        manual_dec = auditor_c.post(
            f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/{CANONICAL_RULE_ID}/decision",
            json={
                "decision_type": "manual_decision",
                "final_outcome": "pass",
                "reason": "Manual verification while Gemini credentials are absent.",
                "linked_evidence_ids": [ev_id],
            },
            headers=csrf_headers(auditor_csrf),
        )
        assert manual_dec.status_code == 200

        # 2. Transient failure then success (bounded retry)
        settings_with_key = settings.model_copy(update={"gemini_api_key": "dummy-key"})
        with session_scope(sf) as session:
            session.execute(
                update(AnalysisJob)
                .where(AnalysisJob.job_id == job_id)
                .values(status="pending", attempt_count=0, completed_at=None, error_code=None)
            )
            session.query(AnalysisFinding).filter(AnalysisFinding.job_id == job_id).delete()

        attempt_counter = 0

        def _transient_then_pass(_kw):
            nonlocal attempt_counter
            attempt_counter += 1
            if attempt_counter == 1:
                raise TimeoutError("transient provider timeout")
            return SimpleNamespace(
                status="completed",
                output_text=json.dumps(
                    {
                        "proposed_outcome": "pass",
                        "observation": "Recovered on retry.",
                        "evidence_ids": [ev_id],
                        "bounding_regions": [],
                    }
                ),
            )

        monkeypatch.setattr(
            "auditra.vision.gemini.genai.Client",
            _make_fake_gemini_client_factory([], _transient_then_pass),
        )
        worker = AnalysisWorker(
            session_factory=sf,
            storage=app.state.storage_backend,
            settings=settings_with_key,
        )
        assert worker.run_once() == "retry_scheduled"
        assert worker.run_once() == "completed"
        assert attempt_counter == 2

        # 3. Exhausted quota (429 RESOURCE_EXHAUSTED) -> non-retryable provider_unavailable
        with session_scope(sf) as session:
            session.execute(
                update(AnalysisJob)
                .where(AnalysisJob.job_id == job_id)
                .values(status="pending", attempt_count=0, completed_at=None, error_code=None)
            )
            session.query(AnalysisFinding).filter(AnalysisFinding.job_id == job_id).delete()

        from google.genai import errors as genai_errors

        quota_exc = genai_errors.APIError(
            429,
            {"error": {"message": "Quota exceeded: RESOURCE_EXHAUSTED"}},
            response=httpx.Response(429),
        )
        monkeypatch.setattr(
            "auditra.vision.gemini.genai.Client",
            _make_fake_gemini_client_factory([], lambda _kw: (_ for _ in ()).throw(quota_exc)),
        )
        worker_q = AnalysisWorker(
            session_factory=sf,
            storage=app.state.storage_backend,
            settings=settings_with_key,
        )
        assert worker_q.run_once() == "provider_unavailable"
        with session_scope(sf) as session:
            j = session.get(AnalysisJob, job_id)
            assert j is not None and j.error_code == "quota_exhausted" and j.retryable is False

        # 4. Malformed JSON -> failed (non-retryable)
        with session_scope(sf) as session:
            session.execute(
                update(AnalysisJob)
                .where(AnalysisJob.job_id == job_id)
                .values(status="pending", attempt_count=0, completed_at=None, error_code=None)
            )
            session.query(AnalysisFinding).filter(AnalysisFinding.job_id == job_id).delete()

        monkeypatch.setattr(
            "auditra.vision.gemini.genai.Client",
            _make_fake_gemini_client_factory(
                [], lambda _kw: SimpleNamespace(status="completed", output_text="{bad json")
            ),
        )
        worker_m = AnalysisWorker(
            session_factory=sf,
            storage=app.state.storage_backend,
            settings=settings_with_key,
        )
        assert worker_m.run_once() == "failed"
        with session_scope(sf) as session:
            j = session.get(AnalysisJob, job_id)
            assert j is not None and j.error_code == "malformed_json" and j.retryable is False

        # 5. Unauthorized evidence ID -> failed (invalid_evidence_ref)
        with session_scope(sf) as session:
            session.execute(
                update(AnalysisJob)
                .where(AnalysisJob.job_id == job_id)
                .values(status="pending", attempt_count=0, completed_at=None, error_code=None)
            )
            session.query(AnalysisFinding).filter(AnalysisFinding.job_id == job_id).delete()

        monkeypatch.setattr(
            "auditra.vision.gemini.genai.Client",
            _make_fake_gemini_client_factory(
                [],
                lambda _kw: SimpleNamespace(
                    status="completed",
                    output_text=json.dumps(
                        {
                            "proposed_outcome": "pass",
                            "observation": "Hallucinated ID.",
                            "evidence_ids": ["ev_unauthorized_999"],
                            "bounding_regions": [],
                        }
                    ),
                ),
            ),
        )
        worker_u = AnalysisWorker(
            session_factory=sf,
            storage=app.state.storage_backend,
            settings=settings_with_key,
        )
        assert worker_u.run_once() == "failed"
        with session_scope(sf) as session:
            j = session.get(AnalysisJob, job_id)
            assert j is not None and j.error_code == "invalid_evidence_ref" and j.retryable is False

        # 6. Missing mandatory reference -> missing_reference_image without calling Gemini
        monkeypatch.setattr(
            "auditra.vision.gemini.genai.Client",
            _make_fake_gemini_client_factory(
                [], lambda _kw: (_ for _ in ()).throw(AssertionError("Gemini must not be called"))
            ),
        )
        with session_scope(sf) as session:
            session.execute(
                update(AuditRule)
                .where(
                    AuditRule.audit_id == CANONICAL_AUDIT_ID,
                    AuditRule.rule_id == CANONICAL_RULE_ID,
                )
                .values(reference_image_required_snapshot=True, reference_image_id_snapshot=None)
            )
            session.execute(
                update(AnalysisJob)
                .where(AnalysisJob.job_id == job_id)
                .values(status="pending", attempt_count=0, completed_at=None, error_code=None)
            )
            session.query(AnalysisFinding).filter(AnalysisFinding.job_id == job_id).delete()

        worker_ref = AnalysisWorker(
            session_factory=sf,
            storage=app.state.storage_backend,
            settings=settings_with_key,
        )
        assert worker_ref.run_once() == "failed"
        with session_scope(sf) as session:
            j = session.get(AnalysisJob, job_id)
            assert j is not None and j.error_code == "missing_reference_image" and j.retryable is False

        # 7. Unrelated preparation failure (empty submission manifest) must NOT misclassify as missing_reference_image
        with session_scope(sf) as session:
            session.execute(
                update(AuditRule)
                .where(
                    AuditRule.audit_id == CANONICAL_AUDIT_ID,
                    AuditRule.rule_id == CANONICAL_RULE_ID,
                )
                .values(reference_image_required_snapshot=False)
            )
            session.query(SubmissionEvidence).filter(
                SubmissionEvidence.audit_id == CANONICAL_AUDIT_ID
            ).delete()
            session.execute(
                update(AnalysisJob)
                .where(AnalysisJob.job_id == job_id)
                .values(status="pending", attempt_count=0, completed_at=None, error_code=None)
            )
            session.query(AnalysisFinding).filter(AnalysisFinding.job_id == job_id).delete()

        assert (
            process_one_job(
                sf,
                storage=app.state.storage_backend,
                settings=settings_with_key,
            )
            == "failed"
        )
        with session_scope(sf) as session:
            j = session.get(AnalysisJob, job_id)
            assert j is not None and j.error_code == "internal_error" and j.retryable is False
    finally:
        engine.dispose()
        app.state.engine.dispose()
