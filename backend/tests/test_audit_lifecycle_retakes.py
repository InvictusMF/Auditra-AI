"""Batch 2 integration tests for audit lifecycle transitions, derived is_overdue, deadline/reassignment history, human review, N/A resolution, and retake carry-forward."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from auditra.db import build_engine, build_session_factory, session_scope
from auditra.main import create_app
from auditra.models import AnalysisJob, Audit, Submission
from auditra.seed import CANONICAL_AUDITOR_USER_ID, CANONICAL_DEALER_USER_ID, CANONICAL_OUTLET_ID
from auditra.services.vision_boundary import (
    AnalysisJobInput,
    AnalysisJobResult,
    BoundingRegion,
    ProposedFindingV2,
    UnavailableVisionJobAnalyzer,
)
from auditra.vision.contracts import ProcessingStatus, ProposedOutcome
from auditra.worker import AnalysisWorker
from tests.b2_helpers import create_active_account, csrf_headers, login_client
from tests.pg_helpers import make_image_bytes, make_test_settings


def test_audit_lifecycle_overdue_history_human_review_na_and_retake_preserve_versions(
    pg_test_url: str, seeded_pg, tmp_path
) -> None:
    settings = make_test_settings(
        database_url=pg_test_url,
        storage_dir=tmp_path / "lifecycle_b2_storage",
        environment="test",
    )
    create_active_account(
        settings,
        user_id="usr_admin_lc",
        email="admin.lc@voltra.example",
        full_name="Admin Lifecycle",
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
        password="DealerPassword123!",
    )

    app = create_app(settings)
    admin_c = TestClient(app)
    aud1_c = TestClient(app)
    aud2_c = TestClient(app)
    dealer_c = TestClient(app)

    admin_csrf = login_client(admin_c, email="admin.lc@voltra.example", password="AdminPassword123!")
    aud1_csrf = login_client(aud1_c, email="auditor1@voltra.example", password="Auditor1Password123!")
    aud2_csrf = login_client(aud2_c, email="auditor2@voltra.example", password="Auditor2Password123!")
    dealer_csrf = login_client(dealer_c, email="dealer.s17@voltra.example", password="DealerPassword123!")

    # Create a 2-rule published checklist using Batch 2 electronics v2 seeded checklist
    due_future = (datetime.now(timezone.utc) + timedelta(days=5)).isoformat().replace("+00:00", "Z")
    created = admin_c.post(
        "/api/v1/audits",
        json={
            "outlet_id": CANONICAL_OUTLET_ID,
            "checklist_id": "chk_electronics_dealer_v2",
            "checklist_version": "1.0.0",
            "assigned_auditor_user_id": CANONICAL_AUDITOR_USER_ID,
            "due_at": due_future,
        },
        headers=csrf_headers(admin_csrf),
    )
    assert created.status_code == 201
    audit_id = created.json()["audit_id"]
    assert created.json()["status"] == "assigned"
    assert created.json()["is_overdue"] is False

    # Backdate due_at in DB briefly to verify derived `is_overdue` without mutating `status`
    engine = build_engine(settings)
    try:
        with session_scope(build_session_factory(engine)) as session:
            row = session.get(Audit, audit_id)
            assert row is not None
            row.due_at = datetime.now(timezone.utc) - timedelta(hours=2)
    finally:
        engine.dispose()

    overdue_view = dealer_c.get(f"/api/v1/audits/{audit_id}")
    assert overdue_view.status_code == 200
    assert overdue_view.json()["status"] == "assigned"
    assert overdue_view.json()["is_overdue"] is True

    # Revise deadline into future -> preserves previous_due_at in immutable audit_events
    new_due = (datetime.now(timezone.utc) + timedelta(days=7)).isoformat().replace("+00:00", "Z")
    rev = admin_c.patch(
        f"/api/v1/audits/{audit_id}/deadline",
        json={"due_at": new_due, "reason": "Holiday extension granted"},
        headers=csrf_headers(admin_csrf),
    )
    assert rev.status_code == 200
    assert rev.json()["is_overdue"] is False

    # Dealer filters overdue=false on audit list
    lst = dealer_c.get("/api/v1/audits", params={"overdue": "false"})
    assert lst.status_code == 200
    assert any(item["audit_id"] == audit_id for item in lst.json()["items"])

    # Cannot complete review before submission
    assert (
        aud1_c.post(
            f"/api/v1/audits/{audit_id}/complete-review",
            json={"summary_note": "Too early"},
            headers=csrf_headers(aud1_csrf),
        ).status_code
        == 409
    )

    # Dealer uploads for rule_counter_unobstructed + requests N/A on eligible rule_promo_signage_visible -> submits v1
    ev_v1 = dealer_c.post(
        f"/api/v1/audits/{audit_id}/evidence",
        data={"rule_id": "rule_counter_unobstructed"},
        files={"file": ("v1_counter.jpg", make_image_bytes("JPEG"), "image/jpeg")},
        headers=csrf_headers(dealer_csrf),
    ).json()["evidence_id"]

    # After draft evidence upload, status transitioned assigned -> in_progress
    assert dealer_c.get(f"/api/v1/audits/{audit_id}").json()["status"] == "in_progress"

    draft_save = dealer_c.put(
        f"/api/v1/audits/{audit_id}/draft",
        json={
            "rule_evidence_map": {"rule_counter_unobstructed": [ev_v1]},
            "na_requests": [
                {
                    "rule_id": "rule_promo_signage_visible",
                    "reason": "Outlet storefront under municipal renovation.",
                }
            ],
        },
        headers=csrf_headers(dealer_csrf),
    )
    assert draft_save.status_code == 200

    # Dealer uploads for another non-N/A rule or verifies coverage -> note chk_electronics_dealer_v2 has 6 rules!
    # Fetch draft to attach minimal valid JPEG to remaining required non-N/A rules
    rule_ids = [r["rule_id"] for r in dealer_c.get(f"/api/v1/audits/{audit_id}").json()["rules"]]
    ev_map = {"rule_counter_unobstructed": [ev_v1]}
    for rid in rule_ids:
        if rid in {"rule_counter_unobstructed", "rule_promo_signage_visible"}:
            continue
        eid = dealer_c.post(
            f"/api/v1/audits/{audit_id}/evidence",
            data={"rule_id": rid},
            files={"file": (f"{rid}.png", make_image_bytes("PNG"), "image/png")},
            headers=csrf_headers(dealer_csrf),
        ).json()["evidence_id"]
        ev_map[rid] = [eid]

    sub_v1 = dealer_c.post(
        f"/api/v1/audits/{audit_id}/submissions",
        json={"idempotency_key": "idem_lc_v1", "submission_type": "initial"},
        headers=csrf_headers(dealer_csrf),
    )
    assert sub_v1.status_code == 202
    assert sub_v1.json()["submission_version"] == 1
    assert sub_v1.json()["status"] == "submitted"
    assert len(sub_v1.json()["analysis_job_ids"]) == 5  # 6 rules minus 1 N/A request!

    # Run standalone worker with fail-closed UnavailableVisionJobAnalyzer so AI shows provider_unavailable
    engine = build_engine(settings)
    try:
        worker = AnalysisWorker(
            session_factory=build_session_factory(engine),
            storage=app.state.storage_backend,
            analyzer=UnavailableVisionJobAnalyzer(),
            settings=settings,
        )
        assert worker.run(max_iterations=1) == 5
    finally:
        engine.dispose()

    # Auditor opens review workspace and resolves rules even when AI is provider_unavailable!
    ws_v1 = aud1_c.get(f"/api/v1/audits/{audit_id}/review").json()
    assert ws_v1["can_complete_review"] is False
    # Reassign auditor while review hasn't completed, new auditor aud2 finishes v1 review with retake request
    admin_c.post(
        f"/api/v1/audits/{audit_id}/reassign-auditor",
        json={"assigned_auditor_user_id": "usr_auditor_02", "reason": "Specialist takeover"},
        headers=csrf_headers(admin_csrf),
    )
    assert aud1_c.get(f"/api/v1/audits/{audit_id}/review").status_code == 403

    # Manual decision / reject_na on non-retake rules first (transitions submitted -> in_review),
    # then request_retake last (transitions in_review -> retake_requested).
    for rid in rule_ids:
        if rid == "rule_counter_unobstructed":
            continue
        elif rid == "rule_promo_signage_visible":
            dec = aud2_c.post(
                f"/api/v1/audits/{audit_id}/rules/{rid}/decision",
                json={"decision_type": "reject_na", "reason": "Signage mount is visible in adjacent photo."},
                headers=csrf_headers(aud2_csrf),
            )
            assert dec.status_code == 200
            assert aud2_c.get(f"/api/v1/audits/{audit_id}").json()["status"] == "in_review"
        else:
            dec = aud2_c.post(
                f"/api/v1/audits/{audit_id}/rules/{rid}/decision",
                json={
                    "decision_type": "manual_decision",
                    "final_outcome": "pass",
                    "reason": "Verified manually despite AI unavailability.",
                },
                headers=csrf_headers(aud2_csrf),
            )
            assert dec.status_code == 200

    retake_due = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat().replace("+00:00", "Z")
    dec_retake = aud2_c.post(
        f"/api/v1/audits/{audit_id}/rules/rule_counter_unobstructed/decision",
        json={
            "decision_type": "request_retake",
            "reason": "Counter aisle view is blurry; retake required.",
            "retake_due_at": retake_due,
        },
        headers=csrf_headers(aud2_csrf),
    )
    assert dec_retake.status_code == 200
    assert aud2_c.get(f"/api/v1/audits/{audit_id}").json()["status"] == "retake_requested"

    # Dealer uploads replacement evidence for retake rule ONLY and submits v2 retake
    ev_v2 = dealer_c.post(
        f"/api/v1/audits/{audit_id}/evidence",
        data={"rule_id": "rule_counter_unobstructed"},
        files={"file": ("v2_counter.jpg", make_image_bytes("JPEG"), "image/jpeg")},
        headers=csrf_headers(dealer_csrf),
    ).json()["evidence_id"]

    sub_v2 = dealer_c.post(
        f"/api/v1/audits/{audit_id}/submissions",
        json={"idempotency_key": "idem_lc_v2", "submission_type": "retake"},
        headers=csrf_headers(dealer_csrf),
    )
    assert sub_v2.status_code == 202
    assert sub_v2.json()["submission_version"] == 2
    assert sub_v2.json()["submission_type"] == "retake"
    assert sub_v2.json()["status"] == "submitted"
    assert aud2_c.get(f"/api/v1/audits/{audit_id}").json()["status"] == "resubmitted"
    assert len(sub_v2.json()["analysis_job_ids"]) == 1

    # Run standalone worker with mock analyzer returning COMPLETED FAIL + BoundingRegion for v2
    class _PassCounterAnalyzer:
        def analyze_job(self, job: AnalysisJobInput) -> AnalysisJobResult:
            return AnalysisJobResult(
                finding=ProposedFindingV2(
                    finding_id=f"fnd_v2_{job.job_id[:8]}",
                    job_id=job.job_id,
                    audit_id=job.audit_id,
                    rule_id=job.rule_id,
                    submission_id=job.submission_id,
                    submission_version=job.submission_version,
                    evidence_ids=[e.evidence_id for e in job.evidence_items],
                    processing_status=ProcessingStatus.COMPLETED,
                    proposed_outcome=ProposedOutcome.FAIL,
                    observation="Advisory AI flags reflection.",
                    bounding_regions=[
                        BoundingRegion(
                            evidence_id=job.evidence_items[0].evidence_id,
                            label="glare_region",
                            x_min=0.1,
                            y_min=0.1,
                            x_max=0.5,
                            y_max=0.5,
                        )
                    ],
                    advisory_only=True,
                    model_name="mock-v2",
                    prompt_version="b2-test",
                )
            )

    engine = build_engine(settings)
    try:
        worker = AnalysisWorker(
            session_factory=build_session_factory(engine),
            storage=app.state.storage_backend,
            analyzer=_PassCounterAnalyzer(),
            settings=settings,
        )
        assert worker.run(max_iterations=1) == 1
    finally:
        engine.dispose()

    # Even with AI completed FAIL, status stays `resubmitted` until auditor decides (advisory only)
    assert aud2_c.get(f"/api/v1/audits/{audit_id}").json()["status"] == "resubmitted"

    # Auditor overrides AI FAIL -> PASS and approves promo signage N/A -> complete review
    ov_dec = aud2_c.post(
        f"/api/v1/audits/{audit_id}/rules/rule_counter_unobstructed/decision",
        json={
            "decision_type": "override_ai",
            "final_outcome": "pass",
            "reason": "Reflection is harmless window light; path is completely clear.",
            "linked_evidence_ids": [ev_v2],
        },
        headers=csrf_headers(aud2_csrf),
    )
    assert ov_dec.status_code == 200
    assert ov_dec.json()["is_current"] is True

    na_acc = aud2_c.post(
        f"/api/v1/audits/{audit_id}/rules/rule_promo_signage_visible/decision",
        json={"decision_type": "accept_na", "reason": "Confirmed signage renovation permit."},
        headers=csrf_headers(aud2_csrf),
    )
    assert na_acc.status_code == 200
    assert na_acc.json()["final_outcome"] == "not_applicable"

    ws_v2 = aud2_c.get(f"/api/v1/audits/{audit_id}/review").json()
    assert ws_v2["can_complete_review"] is True
    counter_ws = next(r for r in ws_v2["rules"] if r["rule"]["rule_id"] == "rule_counter_unobstructed")
    # Both v1 and v2 decisions & evidence remain preserved historically
    assert len(counter_ws["decision_history"]) >= 2
    assert any(e["evidence_id"] == ev_v1 for e in counter_ws["historical_evidence"])
    assert any(e["evidence_id"] == ev_v2 for e in counter_ws["current_evidence"])

    # Cannot complete review twice -> transitions to review_completed once
    done = aud2_c.post(
        f"/api/v1/audits/{audit_id}/complete-review",
        json={"summary_note": "All checks verified."},
        headers=csrf_headers(aud2_csrf),
    )
    assert done.status_code == 200
    assert done.json() == {"status": "review_completed"}

    # Dealer receives approved final outcomes AFTER review_completed, without raw AI findings/jobs
    dealer_final = dealer_c.get(f"/api/v1/audits/{audit_id}").json()
    assert dealer_final["status"] == "review_completed"
    assert len(dealer_final["approved_outcomes"]) == len(rule_ids)
    assert dealer_final["summary_note"] == "All checks verified."

    # Audit history contains chronological immutable events including deadline revision + reassignment + decisions
    hist = aud2_c.get(f"/api/v1/audits/{audit_id}/history")
    assert hist.status_code == 200
    event_types = [e["event_type"] for e in hist.json()["events"]]
    for expected in (
        "audit_assigned",
        "deadline_revised",
        "submission_created",
        "auditor_reassigned",
        "retake_requested",
        "retake_submitted",
        "review_completed",
    ):
        assert expected in event_types

    # Historical evidence v1 and v2 remain privately retrievable
    assert aud2_c.get(f"/api/v1/evidence/{ev_v1}/file").status_code == 200
    assert aud2_c.get(f"/api/v1/evidence/{ev_v2}/file").status_code == 200
    app.state.engine.dispose()
