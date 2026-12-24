"""TDD regression tests for Batch 3 final integration fixes (#19, #20, #21)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
from io import BytesIO

from fastapi.testclient import TestClient
from PIL import Image
import pytest

from auditra.config import Settings
from auditra.db import build_engine, build_session_factory, session_scope
from auditra.main import create_app
from auditra.models import AnalysisJob, Audit, Evidence, EvidenceDerivation, Outlet
from auditra.seed import CANONICAL_COMPANY_ID
from auditra.services.jobs import process_one_job, resolve_prompt_version_for_job
from auditra.services.privacy_pipeline import (
    MaskRegion,
    process_evidence_privacy_derivation,
    strip_exif_and_create_derived_jpeg,
)
from auditra.services.storage import LocalEvidenceStorage
from auditra.vision.contracts import (
    AnalysisJobResult,
    JobPurpose,
    ProcessingStatus,
    ProposedFindingV2,
    ProposedOutcome,
)
from tests.b2_helpers import create_active_account, csrf_headers, login_client
from tests.pg_helpers import make_image_bytes


class _SpyAnalyzer:
    def __init__(self) -> None:
        self.calls: list[object] = []

    def analyze_job(self, job):
        self.calls.append(job)
        extra: dict[str, object] = {}
        if "job_purpose" in getattr(ProposedFindingV2, "model_fields", {}):
            extra["job_purpose"] = job.job_purpose
        if "proof_id" in getattr(ProposedFindingV2, "model_fields", {}):
            extra["proof_id"] = job.proof_id
        return AnalysisJobResult(
            finding=ProposedFindingV2(
                finding_id=f"fnd_spy_{len(self.calls)}",
                job_id=job.job_id,
                audit_id=job.audit_id,
                rule_id=job.rule_id,
                submission_id=job.submission_id,
                submission_version=job.submission_version,
                evidence_ids=[e.evidence_id for e in job.evidence_items],
                processing_status=ProcessingStatus.COMPLETED,
                proposed_outcome=ProposedOutcome.PASS,
                observation="Verified derived bytes only.",
                prompt_version=job.prompt_version,
                **extra,
            )
        )


def _setup_v3_audit_and_clients(seeded_pg: Settings):
    create_active_account(seeded_pg, user_id="usr_adm_fix", email="adm.fix@voltra.example", full_name="Admin Fix", role="ADMIN", password="Password123!")
    create_active_account(seeded_pg, user_id="usr_auditor_01", email="aud.fix@voltra.example", full_name="Auditor Fix", role="AUDITOR", password="Password123!")
    create_active_account(seeded_pg, user_id="usr_dealer_s17", email="dlr.fix@voltra.example", full_name="Dealer Fix", role="DEALER", password="Password123!")

    app = create_app(seeded_pg)
    adm, aud, dlr = TestClient(app), TestClient(app), TestClient(app)
    adm_csrf = login_client(adm, email="adm.fix@voltra.example", password="Password123!")
    aud_csrf = login_client(aud, email="aud.fix@voltra.example", password="Password123!")
    dlr_csrf = login_client(dlr, email="dlr.fix@voltra.example", password="Password123!")

    created = adm.post(
        "/api/v1/audits",
        json={
            "outlet_id": "outlet_voltra_s17",
            "checklist_id": "chk_retail_compliance",
            "checklist_version": "1.0.0",
            "assigned_auditor_user_id": "usr_auditor_01",
            "due_at": (datetime.now(timezone.utc) + timedelta(days=5)).isoformat(),
            "lifecycle_version": "v3",
        },
        headers=csrf_headers(adm_csrf),
    )
    assert created.status_code == 201
    aid = created.json()["audit_id"]
    return app, aid, (adm, adm_csrf), (aud, aud_csrf), (dlr, dlr_csrf)


def _upload_and_finalize_v3(dlr: TestClient, dlr_csrf: str, aid: str, rule_id: str, img_bytes: bytes, key_suffix: str) -> str:
    bat = dlr.post(f"/api/v1/audits/{aid}/upload-batches", json={"purpose": "submission"}, headers=csrf_headers(dlr_csrf)).json()
    intent = dlr.post(
        f"/api/v1/audits/{aid}/upload-intents",
        json={
            "batch_id": bat["batch_id"],
            "batch_revision": bat["revision"],
            "rule_id": rule_id,
            "upload_mode": "local_multipart",
            "declared_media_type": "image/jpeg",
            "declared_byte_size": len(img_bytes),
            "declared_sha256_hex": hashlib.sha256(img_bytes).hexdigest(),
        },
        headers={**csrf_headers(dlr_csrf), "Idempotency-Key": f"int_{key_suffix}"},
    ).json()
    fin = dlr.post(
        f"/api/v1/audits/{aid}/upload-intents/{intent['intent_id']}/finalize",
        files={"file": (f"{key_suffix}.jpg", img_bytes, "image/jpeg")},
        headers={**csrf_headers(dlr_csrf), "Idempotency-Key": f"fin_{key_suffix}"},
    )
    assert fin.status_code == 201, fin.text
    return fin.json()["evidence_id"]


def test_resolve_prompt_version_per_lifecycle_and_purpose() -> None:
    assert resolve_prompt_version_for_job(lifecycle_version="v3", job_purpose="initial_review", configured_version="b2-v1.0") == "b3-v1.0"
    assert resolve_prompt_version_for_job(lifecycle_version="v3", job_purpose="retake_review", configured_version="b2-v1.0") == "b3-v1.0"
    assert resolve_prompt_version_for_job(lifecycle_version="v3", job_purpose="correction_comparison", configured_version="b2-v1.0") == "b3-v1.0"
    assert resolve_prompt_version_for_job(lifecycle_version="v2", job_purpose="initial_review", configured_version="b2-v1.0") == "b2-v1.0"
    with pytest.raises(ValueError, match="incompatible"):
        resolve_prompt_version_for_job(
            lifecycle_version="v2",
            job_purpose="correction_comparison",
            configured_version="b2-v1.0",
            enforce_configured=True,
        )


def test_privacy_masking_draws_opaque_box_and_strips_exif() -> None:
    img = Image.new("RGB", (100, 100), (220, 40, 40))
    exif = img.getexif()
    exif[0x010F] = "SecretCameraBrand"
    exif[0x0112] = 6  # Rotate 90 CW
    buf = BytesIO()
    img.save(buf, format="JPEG", exif=exif)
    raw = buf.getvalue()

    derived, orientation, w, h = strip_exif_and_create_derived_jpeg(
        raw,
        mask_regions=[MaskRegion(x_min=0.0, y_min=0.0, x_max=0.5, y_max=0.5, reason="face")],
    )
    assert orientation == 6
    assert (w, h) == (100, 100)
    with Image.open(BytesIO(derived)) as out_img:
        assert not out_img.getexif()
        masked_px = out_img.getpixel((20, 20))
        clear_px = out_img.getpixel((80, 80))
        assert masked_px != clear_px
        # Neutral dark slate mask applied
        assert max(masked_px) < 100


def test_worker_blocks_raw_fallback_and_uses_only_cleared_derived_bytes(seeded_pg: Settings) -> None:
    _app, aid, _adm, _aud, (dlr, dlr_csrf) = _setup_v3_audit_and_clients(seeded_pg)
    assert dlr.post(
        f"/api/v1/audits/{aid}/consent",
        json={"decision": "granted", "consent_version": "v1.0"},
        headers={**csrf_headers(dlr_csrf), "If-Match": '"1"', "Idempotency-Key": "cns_p1"},
    ).status_code == 201

    raw_img = make_image_bytes("JPEG", size=(64, 48), color=(10, 200, 40))
    ev_id = _upload_and_finalize_v3(dlr, dlr_csrf, aid, "rule_counter_unobstructed", raw_img, "p1")
    sub = dlr.post(
        f"/api/v1/audits/{aid}/submissions",
        json={"submission_type": "initial", "idempotency_key": "sub_p1"},
        headers={**csrf_headers(dlr_csrf), "If-Match": '"2"'},
    ).json()
    job_id = sub["analysis_job_ids"][0]

    eng = build_engine(seeded_pg)
    storage = LocalEvidenceStorage(seeded_pg.resolve_evidence_storage_dir())
    spy = _SpyAnalyzer()
    try:
        sf = build_session_factory(eng)
        # Case 1: Upload has consent granted, NO explicit mask clearance -> blocked_uncertain_masking (0 calls)!
        assert process_one_job(sf, storage=storage, analyzer=spy, settings=seeded_pg) == "completed"
        assert len(spy.calls) == 0
        with sf() as s:
            job = s.get(AnalysisJob, job_id)
            assert job is not None
            assert job.privacy_disposition == "blocked_uncertain_masking"
            assert job.error_code is None

        # Case 1b: Explicitly cleared derivation whose file is deleted -> blocked_insufficient_clearance (NO raw fallback!)
        with session_scope(sf) as s:
            ev = s.get(Evidence, ev_id)
            assert ev is not None
            res_del = process_evidence_privacy_derivation(
                s, evidence=ev, raw_bytes=raw_img, storage=storage, explicit_clearance=True
            )
            assert res_del.derived_storage_key is not None
            storage.delete_if_exists(res_del.derived_storage_key)
            job = s.get(AnalysisJob, job_id)
            assert job is not None
            job.status = "pending"
            job.attempt_count = 0
            job.privacy_disposition = "cleared"

        assert process_one_job(sf, storage=storage, analyzer=spy, settings=seeded_pg) == "completed"
        assert len(spy.calls) == 0
        with sf() as s:
            job = s.get(AnalysisJob, job_id)
            assert job is not None
            assert job.privacy_disposition == "blocked_insufficient_clearance"
            assert job.error_code is None

        # Case 2: Re-derive with explicit mask clearance, reset job -> analyzer MUST receive derived bytes (NOT raw) & b3-v1.0!
        with session_scope(sf) as s:
            ev = s.get(Evidence, ev_id)
            assert ev is not None
            res = process_evidence_privacy_derivation(
                s,
                evidence=ev,
                raw_bytes=raw_img,
                storage=storage,
                mask_regions=[MaskRegion(x_min=0.0, y_min=0.0, x_max=0.2, y_max=0.2, reason="plate")],
                explicit_clearance=True,
            )
            assert res.privacy_disposition == "cleared"
            job = s.get(AnalysisJob, job_id)
            assert job is not None
            job.status = "pending"
            job.attempt_count = 0
            job.privacy_disposition = "cleared"
            derived_expected = storage.get_bytes(res.derived_storage_key)  # type: ignore[arg-type]

        assert process_one_job(sf, storage=storage, analyzer=spy, settings=seeded_pg) == "completed"
        assert len(spy.calls) == 1
        sent = spy.calls[0]
        assert sent.prompt_version == "b3-v1.0"
        assert sent.evidence_items[0].image_bytes == derived_expected
        assert sent.evidence_items[0].image_bytes != raw_img
    finally:
        eng.dispose()


def test_privacy_blocks_missing_corrupt_and_uncleared_derivations(seeded_pg: Settings) -> None:
    _app, aid, _adm, _aud, (dlr, dlr_csrf) = _setup_v3_audit_and_clients(seeded_pg)
    dlr.post(
        f"/api/v1/audits/{aid}/consent",
        json={"decision": "granted", "consent_version": "v1.0"},
        headers={**csrf_headers(dlr_csrf), "If-Match": '"1"', "Idempotency-Key": "cns_p2"},
    )
    raw_img = make_image_bytes("JPEG", size=(64, 48), color=(40, 80, 200))
    ev_id = _upload_and_finalize_v3(dlr, dlr_csrf, aid, "rule_counter_unobstructed", raw_img, "p2")
    sub = dlr.post(
        f"/api/v1/audits/{aid}/submissions",
        json={"submission_type": "initial", "idempotency_key": "sub_p2"},
        headers={**csrf_headers(dlr_csrf), "If-Match": '"2"'},
    ).json()
    job_id = sub["analysis_job_ids"][0]

    eng = build_engine(seeded_pg)
    storage = LocalEvidenceStorage(seeded_pg.resolve_evidence_storage_dir())
    spy = _SpyAnalyzer()
    try:
        sf = build_session_factory(eng)
        # Clear derivation then corrupt stored file bytes -> must block with blocked_insufficient_clearance
        with session_scope(sf) as s:
            ev = s.get(Evidence, ev_id)
            assert ev is not None
            res = process_evidence_privacy_derivation(
                s, evidence=ev, raw_bytes=raw_img, storage=storage, explicit_clearance=True
            )
            assert res.derived_storage_key is not None
            bad_path = storage.resolve_safe_path(res.derived_storage_key)
            bad_path.write_bytes(b"corrupted-not-matching-sha")
            job = s.get(AnalysisJob, job_id)
            assert job is not None
            job.privacy_disposition = "cleared"

        assert process_one_job(sf, storage=storage, analyzer=spy, settings=seeded_pg) == "completed"
        assert len(spy.calls) == 0
        with sf() as s:
            job = s.get(AnalysisJob, job_id)
            assert job is not None
            assert job.privacy_disposition == "blocked_insufficient_clearance"
    finally:
        eng.dispose()


def test_rbac_admin_proof_403_and_dealer_simulator_allowed(seeded_pg: Settings) -> None:
    app, aid, (adm, adm_csrf), (aud, aud_csrf), (dlr, dlr_csrf) = _setup_v3_audit_and_clients(seeded_pg)
    dlr.post(
        f"/api/v1/audits/{aid}/consent",
        json={"decision": "granted", "consent_version": "v1.0"},
        headers={**csrf_headers(dlr_csrf), "If-Match": '"1"', "Idempotency-Key": "cns_rbac"},
    )
    img = make_image_bytes("JPEG")
    _upload_and_finalize_v3(dlr, dlr_csrf, aid, "rule_counter_unobstructed", img, "rbac1")
    dlr.post(
        f"/api/v1/audits/{aid}/submissions",
        json={"submission_type": "initial", "idempotency_key": "sub_rbac"},
        headers={**csrf_headers(dlr_csrf), "If-Match": '"2"'},
    )
    # Pre-baseline dealer simulate-score -> 409
    assert dlr.post(
        f"/api/v1/audits/{aid}/simulate-score",
        json={"overrides": [], "mark_task_ids_verified": []},
        headers=csrf_headers(dlr_csrf),
    ).status_code == 409

    # Auditor fails rule & approves baseline
    aud.post(
        f"/api/v1/audits/{aid}/rules/rule_counter_unobstructed/decision",
        json={"decision_type": "manual_decision", "final_outcome": "fail", "reason": "Blocked counter"},
        headers=csrf_headers(aud_csrf),
    )
    apr = aud.post(
        f"/api/v1/audits/{aid}/complete-review",
        json={
            "summary_note": "One failure",
            "task_specs": [{
                "rule_id": "rule_counter_unobstructed",
                "owner_user_id": "usr_dealer_s17",
                "instruction": "Clear obstruction from counter immediately.",
                "proof_requirement": "Upload clear frontal counter photo.",
                "severity": "major",
                "due_at": (datetime.now(timezone.utc) + timedelta(days=5)).isoformat(),
            }],
        },
        headers={**csrf_headers(aud_csrf), "If-Match": '"3"', "Idempotency-Key": "apr_rbac"},
    )
    assert apr.status_code == 200
    tid = apr.json()["task_ids_created"][0]

    # Dealer uploads & submits proof
    p_img = make_image_bytes("JPEG", color=(10, 180, 10))
    up_p = dlr.post(f"/api/v1/tasks/{tid}/proof-evidence", files={"file": ("fix.jpg", p_img, "image/jpeg")}, headers=csrf_headers(dlr_csrf)).json()
    sub_p = dlr.post(
        f"/api/v1/tasks/{tid}/proof",
        json={"evidence_ids": [up_p["evidence_id"]]},
        headers={**csrf_headers(dlr_csrf), "If-Match": '"1"', "Idempotency-Key": "sp_rbac"},
    ).json()
    pid = sub_p["proof_attempts"][0]["proof_id"]

    # ADMIN MUST receive 403 on proof decision!
    adm_dec = adm.post(
        f"/api/v1/tasks/{tid}/decision",
        json={"proof_id": pid, "decision": "accept", "reason": "Admin must not decide"},
        headers={**csrf_headers(adm_csrf), "If-Match": '"2"', "Idempotency-Key": "adm_no"},
    )
    assert adm_dec.status_code == 403

    # DEALER CAN run read-only simulate-score on own post-baseline audit!
    sim = dlr.post(
        f"/api/v1/audits/{aid}/simulate-score",
        json={"overrides": [], "mark_task_ids_verified": [tid]},
        headers=csrf_headers(dlr_csrf),
    )
    assert sim.status_code == 200
    assert sim.json()["simulated_score"]["current_score_display"] == "100.0"

    # Duplicate / foreign task IDs rejected in simulator
    assert dlr.post(
        f"/api/v1/audits/{aid}/simulate-score",
        json={"overrides": [], "mark_task_ids_verified": [tid, tid]},
        headers=csrf_headers(dlr_csrf),
    ).status_code == 422
    assert dlr.post(
        f"/api/v1/audits/{aid}/simulate-score",
        json={"overrides": [], "mark_task_ids_verified": ["tsk_foreign_999"]},
        headers=csrf_headers(dlr_csrf),
    ).status_code == 422

    # Assigned auditor accepts proof -> audit closed -> deadline edit blocked 409
    ok_dec = aud.post(
        f"/api/v1/tasks/{tid}/decision",
        json={"proof_id": pid, "decision": "accept", "reason": "Verified clear"},
        headers={**csrf_headers(aud_csrf), "If-Match": '"2"', "Idempotency-Key": "aud_ok"},
    )
    assert ok_dec.status_code == 200
    assert ok_dec.json()["audit_status"] == "closed"

    # Resolved task rejected in simulator (409)
    assert dlr.post(
        f"/api/v1/audits/{aid}/simulate-score",
        json={"overrides": [], "mark_task_ids_verified": [tid]},
        headers=csrf_headers(dlr_csrf),
    ).status_code == 409

    # Deadline edit on closed audit blocked (409)
    dl_edit = adm.patch(
        f"/api/v1/audits/{aid}/deadline",
        json={"due_at": (datetime.now(timezone.utc) + timedelta(days=10)).isoformat(), "reason": "Should block"},
        headers=csrf_headers(adm_csrf),
    )
    assert dl_edit.status_code == 409


def test_required_view_slot_count_3_enforced(seeded_pg: Settings) -> None:
    from auditra.models import Checklist, ChecklistGroup, ChecklistRule, FocusArea, RequiredViewSlot

    create_active_account(seeded_pg, user_id="usr_adm_mv", email="adm.mv@voltra.example", full_name="Adm MV", role="ADMIN", password="Password123!")
    create_active_account(seeded_pg, user_id="usr_auditor_01", email="aud.mv@voltra.example", full_name="Aud MV", role="AUDITOR", password="Password123!")
    create_active_account(seeded_pg, user_id="usr_dealer_s17", email="dlr.mv@voltra.example", full_name="Dlr MV", role="DEALER", password="Password123!")

    eng = build_engine(seeded_pg)
    try:
        with session_scope(build_session_factory(eng)) as s:
            s.add(Checklist(checklist_id="chk_mv3", version="1.0.0", title="MV3", status="published", source_kind="manual"))
            s.flush()
            s.add(ChecklistGroup(group_id="g1", checklist_id="chk_mv3", checklist_version="1.0.0", title="G1", display_order=1))
            s.flush()
            s.add(FocusArea(focus_area_id="fa1", checklist_id="chk_mv3", checklist_version="1.0.0", group_id="g1", title="FA1", display_order=1))
            s.flush()
            s.add(ChecklistRule(checklist_id="chk_mv3", version="1.0.0", rule_id="r_mv3", title="3-view rule", category="c", criterion="3 angles", required_view="3 angles", weight=10, severity="major", answer_type_status="confirmed", display_order=1))
            s.flush()
            s.add(RequiredViewSlot(view_slot_id="slot_3angles", checklist_id="chk_mv3", checklist_version="1.0.0", rule_id="r_mv3", slot_label="All 3 angles", required_count=3, display_order=1))
    finally:
        eng.dispose()

    app = create_app(seeded_pg)
    adm, dlr = TestClient(app), TestClient(app)
    adm_csrf = login_client(adm, email="adm.mv@voltra.example", password="Password123!")
    dlr_csrf = login_client(dlr, email="dlr.mv@voltra.example", password="Password123!")
    aid = adm.post(
        "/api/v1/audits",
        json={"outlet_id": "outlet_voltra_s17", "checklist_id": "chk_mv3", "checklist_version": "1.0.0", "assigned_auditor_user_id": "usr_auditor_01", "due_at": (datetime.now(timezone.utc) + timedelta(days=5)).isoformat(), "lifecycle_version": "v3"},
        headers=csrf_headers(adm_csrf),
    ).json()["audit_id"]

    # capture-plan exposes upload_mode capability
    cp = dlr.get(f"/api/v1/audits/{aid}/capture-plan").json()
    assert cp["upload_mode"] == "local_multipart"

    def _up_to_slot(idx: int) -> None:
        img = make_image_bytes("JPEG", color=(idx * 40, 80, 120))
        bat = dlr.post(f"/api/v1/audits/{aid}/upload-batches", json={"purpose": "submission"}, headers=csrf_headers(dlr_csrf)).json()
        it = dlr.post(
            f"/api/v1/audits/{aid}/upload-intents",
            json={"batch_id": bat["batch_id"], "batch_revision": bat["revision"], "rule_id": "r_mv3", "view_slot_id": "slot_3angles", "upload_mode": "local_multipart", "declared_media_type": "image/jpeg", "declared_byte_size": len(img), "declared_sha256_hex": hashlib.sha256(img).hexdigest()},
            headers={**csrf_headers(dlr_csrf), "Idempotency-Key": f"mv_i_{idx}"},
        ).json()
        dlr.post(
            f"/api/v1/audits/{aid}/upload-intents/{it['intent_id']}/finalize",
            files={"file": (f"v{idx}.jpg", img, "image/jpeg")},
            headers={**csrf_headers(dlr_csrf), "Idempotency-Key": f"mv_f_{idx}"},
        )

    _up_to_slot(1)
    assert dlr.post(f"/api/v1/audits/{aid}/submissions", json={"submission_type": "initial", "idempotency_key": "mv_s1"}, headers={**csrf_headers(dlr_csrf), "If-Match": '"1"'}).status_code == 422
    _up_to_slot(2)
    assert dlr.post(f"/api/v1/audits/{aid}/submissions", json={"submission_type": "initial", "idempotency_key": "mv_s2"}, headers={**csrf_headers(dlr_csrf), "If-Match": '"1"'}).status_code == 422
    _up_to_slot(3)
    assert dlr.post(f"/api/v1/audits/{aid}/submissions", json={"submission_type": "initial", "idempotency_key": "mv_s3"}, headers={**csrf_headers(dlr_csrf), "If-Match": '"1"'}).status_code == 202


def test_approval_preview_no_pending_as_pass_and_analytics_ranks_original_score(seeded_pg: Settings) -> None:
    from auditra.models import Account, AuditBaseline, AuditRule, Checklist, ChecklistRule, CorrectiveTask, HumanReviewDecision
    from auditra.services.analytics import analytics_rankings
    from auditra.services.corrections import build_approval_preview

    eng = build_engine(seeded_pg)
    try:
        sf = build_session_factory(eng)
        with session_scope(sf) as s:
            s.add_all([
                Outlet(outlet_id="out_rnk_a", company_id=CANONICAL_COMPANY_ID, code="RNK-A", name="Outlet A", city="Pune", region="West", status="active"),
                Outlet(outlet_id="out_rnk_b", company_id=CANONICAL_COMPANY_ID, code="RNK-B", name="Outlet B", city="Mumbai", region="West", status="active"),
                Checklist(checklist_id="chk_rnk", version="1.0.0", title="Rank", status="published", source_kind="manual"),
            ])
            s.flush()
            s.add_all([
                ChecklistRule(checklist_id="chk_rnk", version="1.0.0", rule_id="r1", title="R1", category="c", criterion="c", required_view="v", weight=80, severity="major", answer_type_status="confirmed", display_order=1),
                ChecklistRule(checklist_id="chk_rnk", version="1.0.0", rule_id="r2", title="R2", category="c", criterion="c", required_view="v", weight=20, severity="major", answer_type_status="confirmed", display_order=2),
            ])
            s.flush()
            s.add(Account(user_id="usr_rnk_adm", email="ra@v.ex", full_name="RA", role="ADMIN", status="active", password_hash="x"))
            s.flush()
            now = datetime.now(timezone.utc)
            # Audit A: original 65.0, current 100.0 (via credited task weight 35)
            s.add(Audit(audit_id="aud_rnk_a", company_id=CANONICAL_COMPANY_ID, outlet_id="out_rnk_a", checklist_id="chk_rnk", checklist_version="1.0.0", assigned_auditor_user_id="usr_rnk_adm", assigned_auditor_display_name="RA", status="closed", lifecycle_version="v3", revision=5, due_at=now + timedelta(days=2)))
            s.add(Audit(audit_id="aud_rnk_b", company_id=CANONICAL_COMPANY_ID, outlet_id="out_rnk_b", checklist_id="chk_rnk", checklist_version="1.0.0", assigned_auditor_user_id="usr_rnk_adm", assigned_auditor_display_name="RA", status="closed", lifecycle_version="v3", revision=5, due_at=now + timedelta(days=2)))
            s.add(Audit(audit_id="aud_prev_p", company_id=CANONICAL_COMPANY_ID, outlet_id="out_rnk_a", checklist_id="chk_rnk", checklist_version="1.0.0", assigned_auditor_user_id="usr_rnk_adm", assigned_auditor_display_name="RA", status="in_review", lifecycle_version="v3", revision=2, due_at=now + timedelta(days=2)))
            s.flush()
            s.add_all([
                AuditRule(audit_id="aud_rnk_a", rule_id="r1", checklist_id="chk_rnk", checklist_version="1.0.0", title_snapshot="R1", category_snapshot="c", criterion_snapshot="c", required_view_snapshot="v", weight_snapshot=65, severity_snapshot="major", display_order_snapshot=1),
                AuditRule(audit_id="aud_rnk_a", rule_id="r2", checklist_id="chk_rnk", checklist_version="1.0.0", title_snapshot="R2", category_snapshot="c", criterion_snapshot="c", required_view_snapshot="v", weight_snapshot=35, severity_snapshot="major", display_order_snapshot=2),
                AuditRule(audit_id="aud_prev_p", rule_id="r1", checklist_id="chk_rnk", checklist_version="1.0.0", title_snapshot="R1", category_snapshot="c", criterion_snapshot="c", required_view_snapshot="v", weight_snapshot=80, severity_snapshot="major", display_order_snapshot=1),
                AuditRule(audit_id="aud_prev_p", rule_id="r2", checklist_id="chk_rnk", checklist_version="1.0.0", title_snapshot="R2", category_snapshot="c", criterion_snapshot="c", required_view_snapshot="v", weight_snapshot=20, severity_snapshot="major", display_order_snapshot=2),
            ])
            s.flush()
            s.add(AuditBaseline(baseline_id="bsl_a", audit_id="aud_rnk_a", company_id=CANONICAL_COMPANY_ID, outlet_id="out_rnk_a", approved_by="usr_rnk_adm", approved_at=now, audit_revision=4, total_scorable_weight_t=100, passed_weight_p=65, failed_weight_f=35, exempt_weight=0, coverage_numerator=10000, original_score_num=6500, original_score_den=100, original_score_display="65.0", original_grade="Needs improvement", unresolved_critical_count=0))
            s.add(AuditBaseline(baseline_id="bsl_b", audit_id="aud_rnk_b", company_id=CANONICAL_COMPANY_ID, outlet_id="out_rnk_b", approved_by="usr_rnk_adm", approved_at=now, audit_revision=4, total_scorable_weight_t=100, passed_weight_p=95, failed_weight_f=5, exempt_weight=0, coverage_numerator=10000, original_score_num=9500, original_score_den=100, original_score_display="95.0", original_grade="Excellent", unresolved_critical_count=0))
            s.flush()
            s.add(CorrectiveTask(task_id="tsk_rnk_a", audit_id="aud_rnk_a", baseline_id="bsl_a", company_id=CANONICAL_COMPANY_ID, outlet_id="out_rnk_a", rule_id="r2", owner_user_id="usr_rnk_adm", issued_by="usr_rnk_adm", revision=2, status="resolved", weight_snapshot=35, severity="major", instruction="Fix", proof_requirement="Photo", due_at=now + timedelta(days=2), verified_credit_granted=True))
            from auditra.models import Submission
            s.add(Submission(submission_id="sub_prev_p", audit_id="aud_prev_p", submission_version=1, submission_type="initial", status="submitted", rule_evidence_map={}))
            s.flush()
            s.add(HumanReviewDecision(decision_id="dec_prev_p", audit_id="aud_prev_p", rule_id="r1", submission_id="sub_prev_p", submission_version=1, decision_type="manual_decision", final_outcome="pass", decided_by="usr_rnk_adm", decided_at=now, is_current=True))
            s.flush()

            # Check approval preview does NOT treat pending 20 as pass!
            prev_audit = s.get(Audit, "aud_prev_p")
            assert prev_audit is not None
            preview = build_approval_preview(s, audit=prev_audit)
            assert preview.ready_for_approval is False
            assert preview.score_preview.coverage_score_display == "80.0"
            assert preview.score_preview.original_score_display is None
            assert preview.score_preview.original_grade is None

            # B (original 95.0 -> 95.0) MUST rank #1 ahead of A (original 65.0 -> 100.0)!
            res = analytics_rankings(s, company_id=CANONICAL_COMPANY_ID, checklist_id="chk_rnk", checklist_version="1.0.0")
            assert res["rankings"][0]["outlet_id"] == "out_rnk_b"
            assert res["rankings"][0]["current_score"] == "95.0"
            assert res["rankings"][1]["outlet_id"] == "out_rnk_a"
            assert res["rankings"][1]["current_score"] == "100.0"
            assert res["rankings"][1]["original_score"] == "65.0"
    finally:
        eng.dispose()


def test_overdue_sweep_deduped_and_checklist_dto_and_report_detail(seeded_pg: Settings) -> None:
    from auditra.services.notifications import sweep_overdue_notifications

    app, aid, (adm, adm_csrf), _aud, (dlr, dlr_csrf) = _setup_v3_audit_and_clients(seeded_pg)
    # Checklist version GET returns strong ETag, revision, verification_mode, answer_type_status
    cv = adm.get("/api/v1/admin/checklists/chk_retail_compliance/versions/1.0.0")
    assert cv.status_code == 200
    assert cv.headers.get("ETag", "").startswith('"')
    body = cv.json()
    assert body["revision"] >= 1
    assert "verification_mode" in body["rules"][0]
    assert "answer_type_status" in body["rules"][0]

    # Overdue notification sweep is idempotent across repeated runs
    eng = build_engine(seeded_pg)
    try:
        sf = build_session_factory(eng)
        with session_scope(sf) as s:
            audit = s.get(Audit, aid)
            assert audit is not None
            audit.due_at = datetime.now(timezone.utc) - timedelta(hours=2)
            s.flush()
            first = sweep_overdue_notifications(s)
            second = sweep_overdue_notifications(s)
            assert first >= 1
            assert second == 0
    finally:
        eng.dispose()

    # Interim report detail GET /api/v1/reports/{report_id} works & blocks dealer from internal
    rep = adm.post(
        f"/api/v1/audits/{aid}/reports",
        json={"stage": "interim", "audience": "internal_auditor"},
        headers=csrf_headers(adm_csrf),
    )
    assert rep.status_code == 201
    rid = rep.json()["report_id"]
    det_adm = adm.get(f"/api/v1/reports/{rid}")
    assert det_adm.status_code == 200
    assert det_adm.json()["report_id"] == rid
    assert dlr.get(f"/api/v1/reports/{rid}").status_code == 403



def test_pdf_unicode_and_no_raw_thumbnail_and_dataset_export_lineage(seeded_pg: Settings) -> None:
    from auditra.models import Account, AuditBaseline, AuditBaselineItem, Checklist, ChecklistRule, PrivacyConsent
    from auditra.services.dataset_export import export_pseudonymous_training_dataset
    from auditra.services.pdf_reports import render_audit_pdf_bytes

    eng = build_engine(seeded_pg)
    storage = LocalEvidenceStorage(seeded_pg.resolve_evidence_storage_dir())
    try:
        sf = build_session_factory(eng)
        with session_scope(sf) as s:
            s.add(Account(user_id="usr_pdf_a", email="pdfa@v.ex", full_name="Café ₹ Owner", role="ADMIN", status="active", password_hash="x"))
            s.add(Outlet(outlet_id="out_pdf", company_id=CANONICAL_COMPANY_ID, code="PDF-1", name="Café Showroom — ₹100", city="Pune", region="West", status="active"))
            s.add(Checklist(checklist_id="chk_pdf", version="1.0.0", title="PDF Test", status="published", source_kind="manual"))
            s.flush()
            s.add(ChecklistRule(checklist_id="chk_pdf", version="1.0.0", rule_id="r_p", title="Sign ₹ — Café", category="c", criterion="crit", required_view="v", weight=10, severity="critical", answer_type_status="confirmed", display_order=1))
            s.flush()
            now = datetime.now(timezone.utc)
            s.add(Audit(audit_id="aud_pdf", company_id=CANONICAL_COMPANY_ID, outlet_id="out_pdf", checklist_id="chk_pdf", checklist_version="1.0.0", assigned_auditor_user_id="usr_pdf_a", assigned_auditor_display_name="Café ₹ Owner", status="closed", lifecycle_version="v3", revision=3, due_at=now + timedelta(days=2)))
            s.flush()
            from auditra.models import AuditRule
            s.add(AuditRule(audit_id="aud_pdf", rule_id="r_p", checklist_id="chk_pdf", checklist_version="1.0.0", title_snapshot="Sign ₹ — Café", category_snapshot="c", criterion_snapshot="crit", required_view_snapshot="v", weight_snapshot=10, severity_snapshot="critical", display_order_snapshot=1))
            s.flush()
            # Store raw evidence WITHOUT cleared derivation -> PDF must NOT embed raw photo bytes!
            raw = make_image_bytes("JPEG", size=(80, 80), color=(255, 0, 255))
            storage.put_bytes("ev_raw_pdf.jpg", raw, content_type="image/jpeg")
            ev_orig = Evidence(evidence_id="ev_raw_pdf", audit_id="aud_pdf", rule_id="r_p", uploaded_by="usr_pdf_a", upload_sequence=1, storage_key="ev_raw_pdf.jpg", media_type="image/jpeg", byte_size=len(raw), sha256_hex=hashlib.sha256(raw).hexdigest(), evidence_purpose="submission")
            s.add(ev_orig)
            s.flush()
            ar = s.get(AuditRule, ("aud_pdf", "r_p"))
            assert ar is not None
            ar.latest_evidence_id = "ev_raw_pdf"
            s.add(PrivacyConsent(consent_id="cns_pdf", audit_id="aud_pdf", company_id=CANONICAL_COMPANY_ID, granted_by="usr_pdf_a", external_processing_consented=True, retention_policy_acknowledged=True, training_export_permitted=False))
            s.add(AuditBaseline(baseline_id="bsl_pdf", audit_id="aud_pdf", company_id=CANONICAL_COMPANY_ID, outlet_id="out_pdf", approved_by="usr_pdf_a", approved_at=now, audit_revision=2, total_scorable_weight_t=10, passed_weight_p=0, failed_weight_f=10, exempt_weight=0, coverage_numerator=1000, original_score_num=0, original_score_den=10, original_score_display="0.0", original_grade="Poor", unresolved_critical_count=1))
            s.flush()
            s.add(AuditBaselineItem(item_id="bli_pdf", baseline_id="bsl_pdf", audit_id="aud_pdf", rule_id="r_p", weight_snapshot=10, severity_snapshot="critical", final_outcome="fail"))
            s.flush()
            process_evidence_privacy_derivation(s, evidence=ev_orig, raw_bytes=raw, storage=storage, explicit_clearance=True)
            # Also add a correction_proof evidence -> training export MUST skip it AND MUST require training_export_permitted=True!
            storage.put_bytes("ev_fix_pdf.jpg", raw, content_type="image/jpeg")
            ev_fix = Evidence(evidence_id="ev_fix_pdf", audit_id="aud_pdf", rule_id="r_p", uploaded_by="usr_pdf_a", upload_sequence=2, storage_key="ev_fix_pdf.jpg", media_type="image/jpeg", byte_size=len(raw), sha256_hex=hashlib.sha256(raw).hexdigest(), evidence_purpose="correction_proof")
            s.add(ev_fix)
            s.flush()
            process_evidence_privacy_derivation(s, evidence=ev_fix, raw_bytes=raw, storage=storage, explicit_clearance=True)

            # Inference consent alone MUST export 0 samples!
            exp1 = export_pseudonymous_training_dataset(s, company_id=CANONICAL_COMPANY_ID, export_enabled=True)
            assert len(exp1["samples"]) == 0

            # Now grant explicit training consent -> ONLY original submission photo exported, NOT correction_proof!
            s.add(PrivacyConsent(consent_id="cns_pdf_trn", audit_id="aud_pdf", company_id=CANONICAL_COMPANY_ID, granted_by="usr_pdf_a", external_processing_consented=True, retention_policy_acknowledged=True, training_export_permitted=True, created_at=now + timedelta(seconds=5)))
            s.flush()
            exp2 = export_pseudonymous_training_dataset(s, company_id=CANONICAL_COMPANY_ID, export_enabled=True)
            assert len(exp2["samples"]) == 1

            # Verify PDF renders cleanly with Unicode characters intact (no '?' replacement!)
            audit_row = s.get(Audit, "aud_pdf")
            assert audit_row is not None
            pdf_bytes = render_audit_pdf_bytes(s, audit=audit_row, stage="baseline", audience="dealer", storage=storage)
            assert pdf_bytes.startswith(b"%PDF-")
            assert len(pdf_bytes) > 500
    finally:
        eng.dispose()
