"""Batch 3 worker privacy fallback, notifications, Asia/Kolkata analytics, PDF reports, and eval/export tests."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib

from fastapi.testclient import TestClient
import pytest

from auditra.api.errors import ApiError
from auditra.config import Settings
from auditra.db import build_engine, build_session_factory, session_scope
from auditra.main import create_app
from auditra.models import (
    Account,
    AnalysisJob,
    Audit,
    AuditBaseline,
    AuditBaselineItem,
    Checklist,
    ChecklistRule,
    Outlet,
    Submission,
    TrainingExportExclusion,
)
from auditra.seed import CANONICAL_COMPANY_ID
from auditra.services.dataset_export import export_pseudonymous_training_dataset
from auditra.services.evaluation_b3 import EvalPredictionCase, compute_batch3_eval_metrics
from auditra.services.jobs import process_one_job
from auditra.services.notifications import emit_notification
from auditra.services.storage import LocalEvidenceStorage
from auditra.vision.contracts import AnalysisJobResult, ProcessingStatus, ProposedFindingV2, ProposedOutcome
from tests.b2_helpers import create_active_account, csrf_headers, login_client
from tests.pg_helpers import make_image_bytes


class _CountingForbiddenAnalyzer:
    def __init__(self) -> None:
        self.calls = 0

    def analyze_job(self, job):
        self.calls += 1
        return AnalysisJobResult(
            finding=ProposedFindingV2(
                finding_id="fnd_should_never_happen",
                job_id=job.job_id,
                audit_id=job.audit_id,
                rule_id=job.rule_id,
                submission_id=job.submission_id,
                submission_version=job.submission_version,
                evidence_ids=[e.evidence_id for e in job.evidence_items],
                processing_status=ProcessingStatus.COMPLETED,
                proposed_outcome=ProposedOutcome.PASS,
                observation="Unexpected call",
            )
        )


def test_worker_privacy_fallback_manual_only_and_notifications(seeded_pg: Settings) -> None:
    create_active_account(seeded_pg, user_id="usr_adm_w", email="adm.w@voltra.example", full_name="Adm W", role="ADMIN", password="Password123!")
    create_active_account(seeded_pg, user_id="usr_auditor_01", email="aud.w@voltra.example", full_name="Rohan", role="AUDITOR", password="Password123!")
    create_active_account(seeded_pg, user_id="usr_dealer_s17", email="dlr.w@voltra.example", full_name="Dealer W", role="DEALER", password="Password123!")

    app = create_app(seeded_pg)
    adm = TestClient(app)
    dlr = TestClient(app)
    adm_csrf = login_client(adm, email="adm.w@voltra.example", password="Password123!")
    dlr_csrf = login_client(dlr, email="dlr.w@voltra.example", password="Password123!")

    created = adm.post(
        "/api/v1/audits",
        json={
            "outlet_id": "outlet_voltra_s17",
            "checklist_id": "chk_retail_compliance",
            "checklist_version": "1.0.0",
            "assigned_auditor_user_id": "usr_auditor_01",
            "due_at": (datetime.now(timezone.utc) + timedelta(days=3)).isoformat(),
            "lifecycle_version": "v3",
        },
        headers=csrf_headers(adm_csrf),
    ).json()
    aid = created["audit_id"]

    # Do NOT grant consent -> upload & submit -> worker must complete with needs_review & ZERO analyzer calls & NOT missing_credentials!
    bat = dlr.post(f"/api/v1/audits/{aid}/upload-batches", json={"purpose": "submission"}, headers=csrf_headers(dlr_csrf)).json()
    img = make_image_bytes("JPEG")
    intent = dlr.post(
        f"/api/v1/audits/{aid}/upload-intents",
        json={
            "batch_id": bat["batch_id"],
            "batch_revision": bat["revision"],
            "rule_id": "rule_counter_unobstructed",
            "upload_mode": "local_multipart",
            "declared_media_type": "image/jpeg",
            "declared_byte_size": len(img),
            "declared_sha256_hex": hashlib.sha256(img).hexdigest(),
        },
        headers={**csrf_headers(dlr_csrf), "Idempotency-Key": "priv_i1"},
    ).json()
    dlr.post(
        f"/api/v1/audits/{aid}/upload-intents/{intent['intent_id']}/finalize",
        files={"file": ("no_consent.jpg", img, "image/jpeg")},
        headers={**csrf_headers(dlr_csrf), "Idempotency-Key": "priv_f1"},
    )
    sub = dlr.post(
        f"/api/v1/audits/{aid}/submissions",
        json={"submission_type": "initial", "idempotency_key": "priv_sub"},
        headers={**csrf_headers(dlr_csrf), "If-Match": '"1"'},
    ).json()
    job_id = sub["analysis_job_ids"][0]

    engine = build_engine(seeded_pg)
    analyzer = _CountingForbiddenAnalyzer()
    storage = LocalEvidenceStorage(seeded_pg.resolve_evidence_storage_dir())
    try:
        sf = build_session_factory(engine)
        res = process_one_job(sf, storage=storage, analyzer=analyzer, settings=seeded_pg)
        assert res == "completed"
        assert analyzer.calls == 0
        with sf() as s:
            job = s.get(AnalysisJob, job_id)
            assert job is not None
            assert job.privacy_disposition == "blocked_consent_absent"
            assert job.error_code is None  # Never mislabeled missing_credentials!

        # Test notification deduplication & priority ordering (unread critical first)
        with session_scope(sf) as s:
            emit_notification(s, recipient_user_id="usr_dealer_s17", company_id=CANONICAL_COMPANY_ID, event_type="info", priority="low", title="Low", body="L", dedupe_key="d_low")
            emit_notification(s, recipient_user_id="usr_dealer_s17", company_id=CANONICAL_COMPANY_ID, event_type="alert", priority="critical", title="Critical", body="C", dedupe_key="d_crit")
            emit_notification(s, recipient_user_id="usr_dealer_s17", company_id=CANONICAL_COMPANY_ID, event_type="alert", priority="critical", title="Critical Dup", body="C2", dedupe_key="d_crit")
    finally:
        engine.dispose()

    notifs = dlr.get("/api/v1/notifications").json()
    assert notifs["unread_count"] == 2
    assert notifs["items"][0]["priority"] == "critical"
    nid = notifs["items"][0]["notification_id"]
    dlr.post(f"/api/v1/notifications/{nid}/read", headers=csrf_headers(dlr_csrf))
    assert dlr.get("/api/v1/notifications/unread-count").json()["unread_count"] == 1


def test_analytics_ist_ties_pdf_redaction_and_eval_export(seeded_pg: Settings) -> None:
    engine = build_engine(seeded_pg)
    try:
        with session_scope(build_session_factory(engine)) as s:
            # Add two extra outlets & tie rankings (1, 1, 3) + cross-version check + IST boundary timestamp
            s.add_all(
                [
                    Outlet(outlet_id="out_tie_a", company_id=CANONICAL_COMPANY_ID, code="OUT-A", name="Outlet A", city="Pune", region="West", status="active"),
                    Outlet(outlet_id="out_tie_b", company_id=CANONICAL_COMPANY_ID, code="OUT-B", name="Outlet B", city="Nashik", region="West", status="active"),
                    Outlet(outlet_id="out_third", company_id=CANONICAL_COMPANY_ID, code="OUT-C", name="Outlet C", city="Delhi", region="North", status="active"),
                    Checklist(checklist_id="chk_an", version="1.0.0", title="Chk v1", status="published", source_kind="manual"),
                    Checklist(checklist_id="chk_an", version="2.0.0", title="Chk v2", status="published", source_kind="manual"),
                ]
            )
            s.flush()
            for v in ("1.0.0", "2.0.0"):
                s.add(ChecklistRule(checklist_id="chk_an", version=v, rule_id="r1", title="R1", category="c", criterion="crit", required_view="view", weight=10, severity="major", answer_type_status="confirmed", display_order=1))
            s.flush()

            # 2026-12-10T18:20:00Z == 2026-12-10 23:50:00 IST (Dec 10 IST)
            # 2026-12-10T18:45:00Z == 2026-12-11 00:15:00 IST (Dec 11 IST)
            entries = [
                ("aud_a", "out_tie_a", "1.0.0", 9, 1, "90.0", "Excellent", datetime(2026, 12, 10, 18, 20, tzinfo=timezone.utc)),
                ("aud_b", "out_tie_b", "1.0.0", 9, 1, "90.0", "Excellent", datetime(2026, 12, 10, 18, 45, tzinfo=timezone.utc)),
                ("aud_c", "out_third", "1.0.0", 7, 3, "70.0", "Needs improvement", datetime(2026, 12, 11, 10, 0, tzinfo=timezone.utc)),
                ("aud_v2", "outlet_voltra_s17", "2.0.0", 10, 0, "100.0", "Excellent", datetime(2026, 12, 12, 10, 0, tzinfo=timezone.utc)),
            ]
            for aid, oid, ver, p, f, disp, gr, app_at in entries:
                s.add(
                    Audit(
                        audit_id=aid,
                        company_id=CANONICAL_COMPANY_ID,
                        outlet_id=oid,
                        checklist_id="chk_an",
                        checklist_version=ver,
                        assigned_auditor_user_id="usr_auditor_01",
                        assigned_auditor_display_name="Rohan",
                        status="closed",
                        lifecycle_version="v3",
                        revision=2,
                        due_at=app_at + timedelta(days=5),
                        reviewed_at=app_at,
                        closed_at=app_at,
                    )
                )
                s.flush()
                s.add(
                    AuditBaseline(
                        baseline_id=f"bsl_{aid}",
                        audit_id=aid,
                        company_id=CANONICAL_COMPANY_ID,
                        outlet_id=oid,
                        approved_by="usr_auditor_01",
                        approved_at=app_at,
                        audit_revision=2,
                        total_scorable_weight_t=10,
                        passed_weight_p=p,
                        failed_weight_f=f,
                        exempt_weight=0,
                        coverage_numerator=1000,
                        original_score_num=100 * p,
                        original_score_den=10,
                        original_score_display=disp,
                        original_grade=gr,
                    )
                )
    finally:
        engine.dispose()

    create_active_account(seeded_pg, user_id="usr_adm_an", email="adm.an@voltra.example", full_name="Adm An", role="ADMIN", password="Password123!")
    create_active_account(seeded_pg, user_id="usr_dealer_s17", email="dlr.an@voltra.example", full_name="Dlr An", role="DEALER", password="Password123!")
    app = create_app(seeded_pg)
    adm = TestClient(app)
    dlr = TestClient(app)
    adm_csrf = login_client(adm, email="adm.an@voltra.example", password="Password123!")
    dlr_csrf = login_client(dlr, email="dlr.an@voltra.example", password="Password123!")

    # Cross-version trends/rankings fail 409 unless scoped to one compatible checklist_version
    assert adm.get("/api/v1/analytics/rankings").status_code == 409

    # Competition ties (1, 1, 3) when scoped to checklist_version=1.0.0
    rk = adm.get("/api/v1/analytics/rankings?checklist_version=1.0.0").json()
    assert [r["rank"] for r in rk["rankings"]] == [1, 1, 3]
    assert rk["regional_averages"]["West"] == "90.0"

    # IST date range check: Dec 10 IST includes aud_a (18:20Z) and excludes aud_b (18:45Z -> Dec 11 IST)
    dd10 = adm.get("/api/v1/analytics/drilldown?checklist_version=1.0.0&start_date=2026-12-10&end_date=2026-12-10").json()
    assert [row["audit_id"] for row in dd10] == ["aud_a"]
    assert dlr.get("/api/v1/analytics/rankings").status_code == 403

    # PDF generation: dealer can only generate/download dealer audience (redacted internal diagnostics); SHA-256 verified
    rep_int = adm.post("/api/v1/audits/aud_v2/reports", json={"stage": "final", "audience": "internal"}, headers=csrf_headers(adm_csrf))
    assert rep_int.status_code == 201
    rep_dlr = dlr.post("/api/v1/audits/aud_v2/reports", json={"stage": "final", "audience": "dealer"}, headers=csrf_headers(dlr_csrf))
    assert rep_dlr.status_code == 201
    assert dlr.post("/api/v1/audits/aud_v2/reports", json={"stage": "final", "audience": "internal"}, headers=csrf_headers(dlr_csrf)).status_code == 403
    assert dlr.get(rep_int.json()["download_url"]).status_code == 403
    dl_pdf = dlr.get(rep_dlr.json()["download_url"])
    assert dl_pdf.status_code == 200
    assert dl_pdf.content.startswith(b"%PDF-")
    assert hashlib.sha256(dl_pdf.content).hexdigest() == rep_dlr.json()["sha256_hex"]

    # Offline evaluation metrics: abstentions count as recall misses!
    eval_rpt = compute_batch3_eval_metrics(
        [
            EvalPredictionCase("c1", "r1", "fail", "fail"),
            EvalPredictionCase("c2", "r1", "fail", "needs_review"),  # recall miss!
            EvalPredictionCase("c3", "r1", "fail", "pass"),  # false pass!
            EvalPredictionCase("c4", "r1", "pass", "pass"),
        ]
    )
    assert eval_rpt.failure_tp == 1 if hasattr(eval_rpt, "failure_tp") else eval_rpt.per_rule["r1"].failure_tp == 1
    assert eval_rpt.per_rule["r1"].failure_fn == 2
    assert eval_rpt.overall_false_pass_rate == pytest.approx(1 / 3)
    assert eval_rpt.overall_manual_review_rate == pytest.approx(0.25)

    # Pseudonymous training export disabled by default -> 403
    eng2 = build_engine(seeded_pg)
    try:
        with build_session_factory(eng2)() as s:
            with pytest.raises(ApiError) as exc_info:
                export_pseudonymous_training_dataset(s, company_id=CANONICAL_COMPANY_ID, export_enabled=False)
            assert exc_info.value.status_code == 403
    finally:
        eng2.dispose()
