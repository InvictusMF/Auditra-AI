"""Batch 3 Priority-2 acceptance matrix: 54-Q E2E lifecycle, concurrency races, reassignment authZ, PR#22 proof routing, streaks, and local timing."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
import time

from fastapi.testclient import TestClient

from auditra.config import Settings
from auditra.db import build_engine, build_session_factory, session_scope
from auditra.main import create_app
from auditra.models import AnalysisFinding, AnalysisJob, AuditBaseline, AuditBaselineItem, OutletRuleStreak
from auditra.services.checklist_import import build_synthetic_54_question_xlsx_bytes
from auditra.services.jobs import process_one_job
from auditra.services.storage import LocalEvidenceStorage
from auditra.vision.contracts import (
    AnalysisJobResult,
    ProcessingStatus,
    ProposedFindingV2,
    ProposedOutcome,
)
from tests.b2_helpers import create_active_account, csrf_headers, login_client
from tests.pg_helpers import make_image_bytes


def test_complete_54q_multibatch_60photos_lifecycle_and_local_perf(seeded_pg: Settings) -> None:
    create_active_account(seeded_pg, user_id="usr_adm_54", email="adm54@voltra.example", full_name="Admin 54", role="ADMIN", password="Password123!")
    create_active_account(seeded_pg, user_id="usr_auditor_01", email="aud54@voltra.example", full_name="Auditor 54", role="AUDITOR", password="Password123!")
    create_active_account(seeded_pg, user_id="usr_dealer_s17", email="dlr54@voltra.example", full_name="Dealer 54", role="DEALER", password="Password123!")

    app = create_app(seeded_pg)
    adm = TestClient(app)
    aud = TestClient(app)
    dlr = TestClient(app)
    adm_csrf = login_client(adm, email="adm54@voltra.example", password="Password123!")
    aud_csrf = login_client(aud, email="aud54@voltra.example", password="Password123!")
    dlr_csrf = login_client(dlr, email="dlr54@voltra.example", password="Password123!")

    xlsx_bytes = build_synthetic_54_question_xlsx_bytes(include_hidden_cols=True)
    imp = adm.post(
        "/api/v1/admin/checklists/import",
        data={"checklist_id": "chk_54_full", "version": "1.0.0", "title": "Full 54Q Standard"},
        files={"file": ("synth54.xlsx", xlsx_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        headers=csrf_headers(adm_csrf),
    )
    assert imp.status_code == 201
    rev = 1
    prev = adm.post(
        "/api/v1/admin/checklists/import/preview",
        files={"file": ("synth54.xlsx", xlsx_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        headers=csrf_headers(adm_csrf),
    ).json()
    for r in prev["rules"]:
        if r["answer_type_status"] == "needs_human_confirmation":
            res = adm.patch(
                f"/api/v1/admin/checklists/chk_54_full/versions/1.0.0/rules/{r['rule_id']}/answer-type",
                json={"verification_mode": "visual_only", "answer_type_status": "confirmed"},
                headers={**csrf_headers(adm_csrf), "If-Match": f'"{rev}"'},
            )
            assert res.status_code == 200
            rev += 1
        if r["reference_image_required"]:
            up_r = adm.post(
                f"/api/v1/admin/checklists/chk_54_full/versions/1.0.0/rules/{r['rule_id']}/reference-image",
                files={"file": ("ref.jpg", make_image_bytes("JPEG"), "image/jpeg")},
                headers=csrf_headers(adm_csrf),
            ).json()
            app_r = adm.post(
                f"/api/v1/admin/checklists/chk_54_full/versions/1.0.0/rules/{r['rule_id']}/reference-approvals",
                json={"reference_image_id": up_r["reference_image_id"]},
                headers={**csrf_headers(adm_csrf), "If-Match": f'"{rev}"'},
            )
            assert app_r.status_code == 200
            rev += 1

    assert adm.post("/api/v1/admin/checklists/chk_54_full/versions/1.0.0/publish", headers=csrf_headers(adm_csrf)).status_code == 200

    created = adm.post(
        "/api/v1/audits",
        json={
            "outlet_id": "outlet_voltra_s17",
            "checklist_id": "chk_54_full",
            "checklist_version": "1.0.0",
            "assigned_auditor_user_id": "usr_auditor_01",
            "due_at": (datetime.now(timezone.utc) + timedelta(days=7)).isoformat(),
            "lifecycle_version": "v3",
        },
        headers=csrf_headers(adm_csrf),
    )
    assert created.status_code == 201
    audit_id = created.json()["audit_id"]
    rules = created.json()["rules"]
    assert len(rules) == 54

    # Fetch capture-plan view_slot_id per rule, consent + 60 images across 3 batches (20 + 20 + 20)
    plan = dlr.get(f"/api/v1/audits/{audit_id}/capture-plan").json()
    slot_by_rule = {r["rule_id"]: r["view_slots"][0]["view_slot_id"] for r in plan["rules"]}

    assert dlr.post(
        f"/api/v1/audits/{audit_id}/consent",
        json={"decision": "granted", "consent_version": "v1.0"},
        headers={**csrf_headers(dlr_csrf), "If-Match": '"1"', "Idempotency-Key": "cns54"},
    ).status_code == 201

    for batch_idx in range(3):
        bat = dlr.post(f"/api/v1/audits/{audit_id}/upload-batches", json={"purpose": "submission"}, headers=csrf_headers(dlr_csrf)).json()
        b_id, b_rev = bat["batch_id"], bat["revision"]
        for slot in range(20):
            global_idx = batch_idx * 20 + slot
            rid = rules[global_idx % 54]["rule_id"]
            img = make_image_bytes("JPEG")
            sha = hashlib.sha256(img).hexdigest()
            intent = dlr.post(
                f"/api/v1/audits/{audit_id}/upload-intents",
                json={
                    "batch_id": b_id,
                    "batch_revision": b_rev,
                    "rule_id": rid,
                    "view_slot_id": slot_by_rule[rid],
                    "upload_mode": "local_multipart",
                    "declared_media_type": "image/jpeg",
                    "declared_byte_size": len(img),
                    "declared_sha256_hex": sha,
                },
                headers={**csrf_headers(dlr_csrf), "Idempotency-Key": f"i54_{global_idx}"},
            ).json()
            b_rev = intent["batch_revision"]
            fin = dlr.post(
                f"/api/v1/audits/{audit_id}/upload-intents/{intent['intent_id']}/finalize",
                files={"file": (f"img_{global_idx}.jpg", img, "image/jpeg")},
                headers={**csrf_headers(dlr_csrf), "Idempotency-Key": f"f54_{global_idx}"},
            )
            assert fin.status_code == 201
            b_rev += 1

    sub = dlr.post(
        f"/api/v1/audits/{audit_id}/submissions",
        json={"submission_type": "initial", "idempotency_key": "sub54_1"},
        headers={**csrf_headers(dlr_csrf), "If-Match": '"2"'},
    )
    assert sub.status_code == 202
    assert len(sub.json()["analysis_job_ids"]) == 54

    # Auditor decides all 54 rules (1 fails, 53 pass)
    fail_rid = rules[0]["rule_id"]
    for idx, r in enumerate(rules):
        outc = "fail" if r["rule_id"] == fail_rid else "pass"
        assert (
            aud.post(
                f"/api/v1/audits/{audit_id}/rules/{r['rule_id']}/decision",
                json={"decision_type": "manual_decision", "final_outcome": outc, "reason": f"Reviewed #{idx+1}"},
                headers=csrf_headers(aud_csrf),
            ).status_code
            == 200
        )

    app_r = aud.post(
        f"/api/v1/audits/{audit_id}/complete-review",
        json={
            "summary_note": "54Q baseline approved",
            "task_specs": [{
                "rule_id": fail_rid,
                "owner_user_id": "usr_dealer_s17",
                "instruction": "Remediate failed signage rule.",
                "proof_requirement": "Upload fresh wide-angle daylight photo.",
                "severity": "major",
                "due_at": (datetime.now(timezone.utc) + timedelta(days=5)).isoformat(),
            }],
        },
        headers={**csrf_headers(aud_csrf), "If-Match": '"3"', "Idempotency-Key": "app54"},
    )
    assert app_r.status_code == 200
    assert len(app_r.json()["task_ids_created"]) == 1

    # Measure analytics & PDF render latency cleanly
    t0 = time.perf_counter()
    ov = adm.get("/api/v1/analytics/overview").json()
    dd = adm.get("/api/v1/analytics/drilldown").json()
    analytics_ms = (time.perf_counter() - t0) * 1000.0
    assert ov["scored_audits"] == 1
    assert dd[0]["original_score"] == ov["average_original_score"]
    assert analytics_ms < 3000.0

    t1 = time.perf_counter()
    pdf_r = adm.post(
        f"/api/v1/audits/{audit_id}/reports",
        json={"stage": "baseline", "audience": "dealer"},
        headers=csrf_headers(adm_csrf),
    )
    pdf_ms = (time.perf_counter() - t1) * 1000.0
    assert pdf_r.status_code == 201
    assert pdf_ms < 10000.0


def test_concurrent_approval_and_proof_decision_races_and_reassignment_authz(seeded_pg: Settings) -> None:
    create_active_account(seeded_pg, user_id="usr_adm_c", email="admc@voltra.example", full_name="Admin C", role="ADMIN", password="Password123!")
    create_active_account(seeded_pg, user_id="usr_auditor_01", email="auda@voltra.example", full_name="Auditor A", role="AUDITOR", password="Password123!")
    create_active_account(seeded_pg, user_id="usr_aud_b", email="audb@voltra.example", full_name="Auditor B", role="AUDITOR", password="Password123!")
    create_active_account(seeded_pg, user_id="usr_dealer_s17", email="dlrc@voltra.example", full_name="Dealer S17", role="DEALER", password="Password123!")
    create_active_account(seeded_pg, user_id="usr_other_dlr", email="other@voltra.example", full_name="Other Dealer", role="DEALER", password="Password123!")

    app = create_app(seeded_pg)
    adm = TestClient(app)
    aud_a = TestClient(app)
    aud_b = TestClient(app)
    dlr = TestClient(app)
    other_dlr = TestClient(app)

    adm_csrf = login_client(adm, email="admc@voltra.example", password="Password123!")
    aud_a_csrf = login_client(aud_a, email="auda@voltra.example", password="Password123!")
    aud_b_csrf = login_client(aud_b, email="audb@voltra.example", password="Password123!")
    dlr_csrf = login_client(dlr, email="dlrc@voltra.example", password="Password123!")
    other_csrf = login_client(other_dlr, email="other@voltra.example", password="Password123!")

    aid = adm.post(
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
    ).json()["audit_id"]

    assert dlr.post(
        f"/api/v1/audits/{aid}/consent",
        json={"decision": "granted", "consent_version": "v1.0"},
        headers={**csrf_headers(dlr_csrf), "If-Match": '"1"', "Idempotency-Key": "race_cns"},
    ).status_code == 201

    bat = dlr.post(f"/api/v1/audits/{aid}/upload-batches", json={"purpose": "submission"}, headers=csrf_headers(dlr_csrf)).json()
    img = make_image_bytes("JPEG")
    intent = dlr.post(
        f"/api/v1/audits/{aid}/upload-intents",
        json={"batch_id": bat["batch_id"], "batch_revision": bat["revision"], "rule_id": "rule_counter_unobstructed", "upload_mode": "local_multipart", "declared_media_type": "image/jpeg", "declared_byte_size": len(img), "declared_sha256_hex": hashlib.sha256(img).hexdigest()},
        headers={**csrf_headers(dlr_csrf), "Idempotency-Key": "ri_1"},
    ).json()
    dlr.post(f"/api/v1/audits/{aid}/upload-intents/{intent['intent_id']}/finalize", files={"file": ("c.jpg", img, "image/jpeg")}, headers={**csrf_headers(dlr_csrf), "Idempotency-Key": "rf_1"})
    dlr.post(f"/api/v1/audits/{aid}/submissions", json={"submission_type": "initial", "idempotency_key": "rsub_1"}, headers={**csrf_headers(dlr_csrf), "If-Match": '"2"'})

    aud_a.post(
        f"/api/v1/audits/{aid}/rules/rule_counter_unobstructed/decision",
        json={"decision_type": "manual_decision", "final_outcome": "fail", "reason": "Blocked"},
        headers=csrf_headers(aud_a_csrf),
    )

    # Concurrent approval race: 2 distinct keys on same If-Match='"3"' -> one 200, one 412!
    race_specs = [{
        "rule_id": "rule_counter_unobstructed",
        "owner_user_id": "usr_dealer_s17",
        "instruction": "Clear obstruction from counter.",
        "proof_requirement": "Upload clear counter photo.",
        "severity": "major",
        "due_at": (datetime.now(timezone.utc) + timedelta(days=5)).isoformat(),
    }]
    def _approve(key: str) -> int:
        c = TestClient(app)
        csrf = login_client(c, email="auda@voltra.example", password="Password123!")
        return c.post(
            f"/api/v1/audits/{aid}/complete-review",
            json={"summary_note": "Parallel approval", "task_specs": race_specs},
            headers={**csrf_headers(csrf), "If-Match": '"3"', "Idempotency-Key": key},
        ).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = sorted(pool.map(_approve, ["race_k1", "race_k2"]))
    assert statuses == [200, 412]

    task = dlr.get(f"/api/v1/tasks?audit_id={aid}").json()[0]
    tid = task["task_id"]

    # Non-owning dealer blocked 403 on proof upload and proof submission
    assert other_dlr.post(f"/api/v1/tasks/{tid}/proof-evidence", files={"file": ("x.jpg", img, "image/jpeg")}, headers=csrf_headers(other_csrf)).status_code == 403
    assert other_dlr.post(f"/api/v1/tasks/{tid}/proof", json={"evidence_ids": ["ev_fake"]}, headers={**csrf_headers(other_csrf), "If-Match": '"1"', "Idempotency-Key": "op1"}).status_code == 403

    # Dealer submits proof, enqueueing correction_comparison job -> execute worker with PR #22 style mock analyzer!
    up = dlr.post(f"/api/v1/tasks/{tid}/proof-evidence", files={"file": ("fix.jpg", make_image_bytes("JPEG"), "image/jpeg")}, headers=csrf_headers(dlr_csrf)).json()
    sub_p = dlr.post(
        f"/api/v1/tasks/{tid}/proof",
        json={"evidence_ids": [up["evidence_id"]]},
        headers={**csrf_headers(dlr_csrf), "If-Match": '"1"', "Idempotency-Key": "dp_1"},
    ).json()
    pid = sub_p["proof_attempts"][0]["proof_id"]

    class _MockPr22CorrectionAnalyzer:
        def analyze_job(self, job):
            if hasattr(job, "job_purpose"):
                assert job.job_purpose == "correction_comparison"
            if hasattr(job, "proof_id"):
                assert job.proof_id == pid
            if hasattr(job, "original_evidence_items"):
                assert len(job.original_evidence_items) >= 1
            extra = {}
            if "job_purpose" in getattr(ProposedFindingV2, "model_fields", {}):
                extra["job_purpose"] = getattr(job, "job_purpose", None)
            if "proof_id" in getattr(ProposedFindingV2, "model_fields", {}):
                extra["proof_id"] = pid
            return AnalysisJobResult(
                finding=ProposedFindingV2(
                    finding_id="fnd_corr_mock",
                    job_id=job.job_id,
                    audit_id=job.audit_id,
                    rule_id=job.rule_id,
                    submission_id=job.submission_id,
                    submission_version=job.submission_version,
                    evidence_ids=[e.evidence_id for e in job.evidence_items],
                    processing_status=ProcessingStatus.COMPLETED,
                    proposed_outcome=ProposedOutcome.PASS,
                    observation="Before/after comparison confirms clearance restored.",
                    **extra,
                )
            )

    eng = build_engine(seeded_pg)
    try:
        sf = build_session_factory(eng)
        st = LocalEvidenceStorage(seeded_pg.resolve_evidence_storage_dir())
        from sqlalchemy import select
        from auditra.models import Evidence
        from auditra.services.privacy_pipeline import process_evidence_privacy_derivation

        with session_scope(sf) as s:
            for ev in s.execute(select(Evidence).where(Evidence.audit_id == aid)).scalars().all():
                raw = st.get_bytes(ev.storage_key)
                process_evidence_privacy_derivation(s, evidence=ev, raw_bytes=raw, storage=st, explicit_clearance=True)
        # Drain the initial_review job first so the next claimed job is the correction_comparison proof job.
        from auditra.models import AnalysisJob
        with session_scope(sf) as s:
            for j in s.execute(select(AnalysisJob).where(AnalysisJob.audit_id == aid, AnalysisJob.job_purpose != "correction_comparison")).scalars().all():
                j.status = "completed"
        analyzer = _MockPr22CorrectionAnalyzer()
        called_counter = [0]
        orig_analyze = analyzer.analyze_job
        def _counted(job):
            called_counter[0] += 1
            return orig_analyze(job)
        analyzer.analyze_job = _counted  # type: ignore[method-assign]
        assert process_one_job(sf, storage=st, analyzer=analyzer, settings=seeded_pg) == "completed"
        assert called_counter[0] == 1
    finally:
        eng.dispose()

    # Reassign audit from Auditor A -> Auditor B cleanly; Auditor A loses access (403), Auditor B takes over!
    reas = adm.post(
        f"/api/v1/audits/{aid}/reassign-auditor",
        json={"assigned_auditor_user_id": "usr_aud_b", "reason": "Rotation coverage"},
        headers=csrf_headers(adm_csrf),
    )
    assert reas.status_code == 200
    assert aud_a.post(f"/api/v1/tasks/{tid}/decision", json={"proof_id": pid, "decision": "accept", "reason": "Stale"}, headers={**csrf_headers(aud_a_csrf), "If-Match": f'"{sub_p["revision"]}"', "Idempotency-Key": "old_aud"}).status_code == 403

    # Concurrent proof decision race under Auditor B: one 200, one 412!
    def _decide(key: str) -> int:
        c = TestClient(app)
        csrf = login_client(c, email="audb@voltra.example", password="Password123!")
        return c.post(
            f"/api/v1/tasks/{tid}/decision",
            json={"proof_id": pid, "decision": "accept", "reason": "Verified clean"},
            headers={**csrf_headers(csrf), "If-Match": f'"{sub_p["revision"]}"', "Idempotency-Key": key},
        ).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        d_statuses = sorted(pool.map(_decide, ["dec_r1", "dec_r2"]))
    assert d_statuses == [200, 412]


def test_repeat_failure_streak_increments_and_resets_on_pass(seeded_pg: Settings) -> None:
    create_active_account(seeded_pg, user_id="usr_adm_st", email="admst@voltra.example", full_name="Adm St", role="ADMIN", password="Password123!")
    create_active_account(seeded_pg, user_id="usr_auditor_01", email="audst@voltra.example", full_name="Aud St", role="AUDITOR", password="Password123!")
    create_active_account(seeded_pg, user_id="usr_dealer_s17", email="dlrst@voltra.example", full_name="Dlr St", role="DEALER", password="Password123!")

    app = create_app(seeded_pg)
    adm = TestClient(app)
    aud = TestClient(app)
    dlr = TestClient(app)
    adm_csrf = login_client(adm, email="admst@voltra.example", password="Password123!")
    aud_csrf = login_client(aud, email="audst@voltra.example", password="Password123!")
    dlr_csrf = login_client(dlr, email="dlrst@voltra.example", password="Password123!")

    repeat_flags: list[bool] = []
    for run_idx, outcome in enumerate(["fail", "fail", "pass"], start=1):
        aid = adm.post(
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
        ).json()["audit_id"]
        bat = dlr.post(f"/api/v1/audits/{aid}/upload-batches", json={"purpose": "submission"}, headers=csrf_headers(dlr_csrf)).json()
        img = make_image_bytes("JPEG")
        intent = dlr.post(
            f"/api/v1/audits/{aid}/upload-intents",
            json={"batch_id": bat["batch_id"], "batch_revision": bat["revision"], "rule_id": "rule_counter_unobstructed", "upload_mode": "local_multipart", "declared_media_type": "image/jpeg", "declared_byte_size": len(img), "declared_sha256_hex": hashlib.sha256(img).hexdigest()},
            headers={**csrf_headers(dlr_csrf), "Idempotency-Key": f"sti_{run_idx}"},
        ).json()
        dlr.post(f"/api/v1/audits/{aid}/upload-intents/{intent['intent_id']}/finalize", files={"file": ("s.jpg", img, "image/jpeg")}, headers={**csrf_headers(dlr_csrf), "Idempotency-Key": f"stf_{run_idx}"})
        dlr.post(f"/api/v1/audits/{aid}/submissions", json={"submission_type": "initial", "idempotency_key": f"sts_{run_idx}"}, headers={**csrf_headers(dlr_csrf), "If-Match": '"1"'})
        aud.post(f"/api/v1/audits/{aid}/rules/rule_counter_unobstructed/decision", json={"decision_type": "manual_decision", "final_outcome": outcome, "reason": f"Run {run_idx}"}, headers=csrf_headers(aud_csrf))
        st_body = (
            {
                "task_specs": [{
                    "rule_id": "rule_counter_unobstructed",
                    "owner_user_id": "usr_dealer_s17",
                    "instruction": f"Remediate streak run {run_idx}.",
                    "proof_requirement": "Upload clear counter view.",
                    "severity": "major",
                    "due_at": (datetime.now(timezone.utc) + timedelta(days=5)).isoformat(),
                }]
            }
            if outcome == "fail"
            else {}
        )
        app_r = aud.post(f"/api/v1/audits/{aid}/complete-review", json=st_body, headers={**csrf_headers(aud_csrf), "If-Match": '"2"', "Idempotency-Key": f"sta_{run_idx}"}).json()
        eng = build_engine(seeded_pg)
        try:
            with build_session_factory(eng)() as s:
                item = s.query(AuditBaselineItem).filter_by(baseline_id=app_r["baseline_id"]).one()
                repeat_flags.append(bool(item.is_repeat_failure))
                if run_idx == 3:
                    st = s.query(OutletRuleStreak).filter_by(outlet_id="outlet_voltra_s17").one()
                    assert st.consecutive_fail_count == 0
        finally:
            eng.dispose()

    assert repeat_flags == [False, True, False]
