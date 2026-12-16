"""Phase 3 regression tests for PostgreSQL lock races, multi-rule retakes, shared-evidence concurrency, linked evidence integrity, and absolute session expiry."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import threading

from fastapi.testclient import TestClient
from sqlalchemy import select

from auditra.db import build_engine, build_session_factory, session_scope
from auditra.main import create_app
from auditra.models import AnalysisFinding, AnalysisJob, AuthSession
from auditra.seed import CANONICAL_AUDITOR_USER_ID, CANONICAL_DEALER_USER_ID, CANONICAL_OUTLET_ID
from auditra.services.jobs import ClaimedBatch2Job, execute_claimed_job
from auditra.services.vision_boundary import (
    AnalysisJobInput,
    AnalysisJobResult,
    ProposedFindingV2,
)
from auditra.vision.contracts import ProcessingStatus, ProposedOutcome
from tests.b2_helpers import create_active_account, csrf_headers, login_client
from tests.pg_helpers import make_image_bytes, make_test_settings


def test_concurrent_reassignment_account_disable_and_absolute_expiry(
    pg_test_url: str, seeded_pg, tmp_path
) -> None:
    settings = make_test_settings(
        database_url=pg_test_url,
        storage_dir=tmp_path / "p3_race_storage",
        environment="test",
    )
    create_active_account(
        settings,
        user_id="usr_admin_p3",
        email="admin.p3@voltra.example",
        full_name="Admin P3",
        role="ADMIN",
        password="AdminPassword123!",
    )
    create_active_account(
        settings,
        user_id=CANONICAL_AUDITOR_USER_ID,
        email="aud1.p3@voltra.example",
        full_name="Auditor One",
        role="AUDITOR",
        password="Auditor1Password123!",
    )
    create_active_account(
        settings,
        user_id="usr_auditor_02",
        email="aud2.p3@voltra.example",
        full_name="Auditor Two",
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
    dealer_c = TestClient(app)

    admin_csrf = login_client(admin_c, email="admin.p3@voltra.example", password="AdminPassword123!")
    aud1_csrf = login_client(aud1_c, email="aud1.p3@voltra.example", password="Auditor1Password123!")
    dealer_csrf = login_client(dealer_c, email="dealer.s17@voltra.example", password="DealerPassword123!")

    # Verify absolute 12h expiry fails closed even when idle_expires_at is still in future
    engine = build_engine(settings)
    try:
        with session_scope(build_session_factory(engine)) as session:
            sess = session.execute(
                select(AuthSession).where(
                    AuthSession.user_id == CANONICAL_DEALER_USER_ID,
                    AuthSession.revoked_at.is_(None),
                )
            ).scalar_one()
            sess.idle_expires_at = datetime.now(timezone.utc) + timedelta(minutes=20)
            sess.absolute_expires_at = datetime.now(timezone.utc) - timedelta(seconds=5)
    finally:
        engine.dispose()
    assert dealer_c.get("/api/v1/auth/me").status_code == 401
    dealer_csrf = login_client(dealer_c, email="dealer.s17@voltra.example", password="DealerPassword123!")

    # Create a multi-rule audit on chk_electronics_dealer_v2 and submit it
    created = admin_c.post(
        "/api/v1/audits",
        json={
            "outlet_id": CANONICAL_OUTLET_ID,
            "checklist_id": "chk_electronics_dealer_v2",
            "checklist_version": "1.0.0",
            "assigned_auditor_user_id": CANONICAL_AUDITOR_USER_ID,
            "due_at": (datetime.now(timezone.utc) + timedelta(days=4)).isoformat().replace("+00:00", "Z"),
        },
        headers=csrf_headers(admin_csrf),
    )
    assert created.status_code == 201
    audit_id = created.json()["audit_id"]
    rules = [r["rule_id"] for r in created.json()["rules"]]
    ev_by_rule: dict[str, str] = {}
    for rid in rules:
        up = dealer_c.post(
            f"/api/v1/audits/{audit_id}/evidence",
            data={"rule_id": rid},
            files={"file": (f"{rid}.jpg", make_image_bytes("JPEG"), "image/jpeg")},
            headers=csrf_headers(dealer_csrf),
        )
        assert up.status_code == 201
        ev_by_rule[rid] = up.json()["evidence_id"]
    sub = dealer_c.post(
        f"/api/v1/audits/{audit_id}/submissions",
        json={"idempotency_key": "idem_race_sub", "submission_type": "initial"},
        headers=csrf_headers(dealer_csrf),
    )
    assert sub.status_code == 202

    # Concurrent race: Admin reassigns auditor while Auditor 1 attempts to record a manual decision
    barrier = threading.Barrier(2)

    def _reassign() -> int:
        c = TestClient(app)
        csrf = login_client(c, email="admin.p3@voltra.example", password="AdminPassword123!")
        barrier.wait(timeout=5.0)
        return c.post(
            f"/api/v1/audits/{audit_id}/reassign-auditor",
            json={"assigned_auditor_user_id": "usr_auditor_02", "reason": "Race test"},
            headers=csrf_headers(csrf),
        ).status_code

    def _decide() -> int:
        barrier.wait(timeout=5.0)
        return aud1_c.post(
            f"/api/v1/audits/{audit_id}/rules/{rules[0]}/decision",
            json={
                "decision_type": "manual_decision",
                "final_outcome": "pass",
                "reason": "Racing decision",
            },
            headers=csrf_headers(aud1_csrf),
        ).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        f_re = pool.submit(_reassign)
        f_dec = pool.submit(_decide)
        assert f_re.result() == 200
        dec_status = f_dec.result()
    assert dec_status in {200, 403}

    # Immediately AFTER reassignment commits, Auditor 1 MUST always get 403 on both decision & complete-review
    assert (
        aud1_c.post(
            f"/api/v1/audits/{audit_id}/rules/{rules[1]}/decision",
            json={
                "decision_type": "manual_decision",
                "final_outcome": "pass",
                "reason": "Post-reassignment",
            },
            headers=csrf_headers(aud1_csrf),
        ).status_code
        == 403
    )
    assert (
        aud1_c.post(
            f"/api/v1/audits/{audit_id}/complete-review",
            json={"summary_note": "Unauthorized"},
            headers=csrf_headers(aud1_csrf),
        ).status_code
        == 403
    )

    # Disabling dealer revokes upload capability cleanly
    assert (
        admin_c.post(
            f"/api/v1/admin/accounts/{CANONICAL_DEALER_USER_ID}/disable",
            headers=csrf_headers(admin_csrf),
        ).status_code
        == 200
    )
    assert dealer_c.get("/api/v1/auth/me").status_code == 401
    app.state.engine.dispose()


def test_sequential_multi_retake_and_linked_evidence_version_integrity(
    pg_test_url: str, seeded_pg, tmp_path
) -> None:
    settings = make_test_settings(
        database_url=pg_test_url,
        storage_dir=tmp_path / "p3_multi_retake_storage",
        environment="test",
    )
    create_active_account(
        settings,
        user_id="usr_admin_mr",
        email="admin.mr@voltra.example",
        full_name="Admin MR",
        role="ADMIN",
        password="AdminPassword123!",
    )
    create_active_account(
        settings,
        user_id=CANONICAL_AUDITOR_USER_ID,
        email="aud.mr@voltra.example",
        full_name="Rohan Kulkarni",
        role="AUDITOR",
        password="AuditorPassword123!",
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
    aud_c = TestClient(app)
    dealer_c = TestClient(app)

    admin_csrf = login_client(admin_c, email="admin.mr@voltra.example", password="AdminPassword123!")
    aud_csrf = login_client(aud_c, email="aud.mr@voltra.example", password="AuditorPassword123!")
    dealer_csrf = login_client(dealer_c, email="dealer.s17@voltra.example", password="DealerPassword123!")

    # Create a 2-rule published checklist
    assert (
        admin_c.post(
            "/api/v1/admin/checklists",
            json={"checklist_id": "chk_mr_2", "version": "1.0.0", "title": "Multi-Retake 2 Rules"},
            headers=csrf_headers(admin_csrf),
        ).status_code
        == 201
    )
    for idx, rid in enumerate(("rule_mr_1", "rule_mr_2"), start=1):
        assert (
            admin_c.post(
                "/api/v1/admin/checklists/chk_mr_2/versions/1.0.0/rules",
                json={
                    "rule_id": rid,
                    "title": f"MR Rule {idx}",
                    "category": "ops",
                    "criterion": "Criterion",
                    "required_view": "View",
                    "weight": 5,
                    "severity": "major",
                    "na_eligible": False,
                    "reference_image_required": False,
                    "display_order": idx,
                },
                headers=csrf_headers(admin_csrf),
            ).status_code
            == 201
        )
    assert (
        admin_c.post(
            "/api/v1/admin/checklists/chk_mr_2/versions/1.0.0/publish",
            headers=csrf_headers(admin_csrf),
        ).status_code
        == 200
    )

    due = (datetime.now(timezone.utc) + timedelta(days=5)).isoformat().replace("+00:00", "Z")
    audit_id = admin_c.post(
        "/api/v1/audits",
        json={
            "outlet_id": CANONICAL_OUTLET_ID,
            "checklist_id": "chk_mr_2",
            "checklist_version": "1.0.0",
            "assigned_auditor_user_id": CANONICAL_AUDITOR_USER_ID,
            "due_at": due,
        },
        headers=csrf_headers(admin_csrf),
    ).json()["audit_id"]

    ev1_r1 = dealer_c.post(
        f"/api/v1/audits/{audit_id}/evidence",
        data={"rule_id": "rule_mr_1"},
        files={"file": ("r1.jpg", make_image_bytes("JPEG"), "image/jpeg")},
        headers=csrf_headers(dealer_csrf),
    ).json()["evidence_id"]
    ev1_r2 = dealer_c.post(
        f"/api/v1/audits/{audit_id}/evidence",
        data={"rule_id": "rule_mr_2"},
        files={"file": ("r2.jpg", make_image_bytes("JPEG"), "image/jpeg")},
        headers=csrf_headers(dealer_csrf),
    ).json()["evidence_id"]

    # Create unsubmitted stray evidence for rule_mr_1 that stays in draft
    assert (
        dealer_c.post(
            f"/api/v1/audits/{audit_id}/submissions",
            json={"idempotency_key": "idem_mr_v1", "submission_type": "initial"},
            headers=csrf_headers(dealer_csrf),
        ).status_code
        == 202
    )

    # Sequential per-rule retake requests matching frontend multi-rule batch loop: BOTH succeed!
    retake_due_1 = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat().replace("+00:00", "Z")
    retake_due_2 = (datetime.now(timezone.utc) + timedelta(days=3)).isoformat().replace("+00:00", "Z")
    r_ret1 = aud_c.post(
        f"/api/v1/audits/{audit_id}/rules/rule_mr_1/decision",
        json={
            "decision_type": "request_retake",
            "reason": "Rule 1 blurry",
            "linked_evidence_ids": [ev1_r1],
            "retake_due_at": retake_due_1,
        },
        headers=csrf_headers(aud_csrf),
    )
    assert r_ret1.status_code == 200

    # Linking cross-rule evidence (ev1_r2 on rule_mr_1) is rejected with 422
    bad_link = aud_c.post(
        f"/api/v1/audits/{audit_id}/rules/rule_mr_2/decision",
        json={
            "decision_type": "request_retake",
            "reason": "Bad cross-rule link",
            "linked_evidence_ids": [ev1_r1],
            "retake_due_at": retake_due_2,
        },
        headers=csrf_headers(aud_csrf),
    )
    assert bad_link.status_code == 422

    # 2nd rule retake succeeds while audit is already in `retake_requested`
    r_ret2 = aud_c.post(
        f"/api/v1/audits/{audit_id}/rules/rule_mr_2/decision",
        json={
            "decision_type": "request_retake",
            "reason": "Rule 2 obstructed",
            "linked_evidence_ids": [ev1_r2],
            "retake_due_at": retake_due_2,
        },
        headers=csrf_headers(aud_csrf),
    )
    assert r_ret2.status_code == 200

    # Duplicate open retake on same rule returns 409 CONFLICT
    assert (
        aud_c.post(
            f"/api/v1/audits/{audit_id}/rules/rule_mr_1/decision",
            json={
                "decision_type": "request_retake",
                "reason": "Dup open retake",
                "retake_due_at": retake_due_2,
            },
            headers=csrf_headers(aud_csrf),
        ).status_code
        == 409
    )

    # Non-retake manual decision while `retake_requested` still returns 409 INVALID_STATE_TRANSITION
    assert (
        aud_c.post(
            f"/api/v1/audits/{audit_id}/rules/rule_mr_1/decision",
            json={
                "decision_type": "manual_decision",
                "final_outcome": "pass",
                "reason": "Forbidden during retake_requested",
            },
            headers=csrf_headers(aud_csrf),
        ).status_code
        == 409
    )

    # Dealer must upload replacements for BOTH open retake rules before v2 submission
    ev2_r1 = dealer_c.post(
        f"/api/v1/audits/{audit_id}/evidence",
        data={"rule_id": "rule_mr_1"},
        files={"file": ("r1_v2.png", make_image_bytes("PNG"), "image/png")},
        headers=csrf_headers(dealer_csrf),
    ).json()["evidence_id"]
    # Uploading for only 1 of 2 retake rules blocks submission (422 SUBMISSION_INCOMPLETE)
    assert (
        dealer_c.post(
            f"/api/v1/audits/{audit_id}/submissions",
            json={"idempotency_key": "idem_mr_v2_partial", "submission_type": "retake"},
            headers=csrf_headers(dealer_csrf),
        ).status_code
        == 422
    )
    ev2_r2 = dealer_c.post(
        f"/api/v1/audits/{audit_id}/evidence",
        data={"rule_id": "rule_mr_2"},
        files={"file": ("r2_v2.png", make_image_bytes("PNG"), "image/png")},
        headers=csrf_headers(dealer_csrf),
    ).json()["evidence_id"]
    assert (
        dealer_c.post(
            f"/api/v1/audits/{audit_id}/submissions",
            json={"idempotency_key": "idem_mr_v2_ok", "submission_type": "retake"},
            headers=csrf_headers(dealer_csrf),
        ).status_code
        == 202
    )

    # Stale v1 evidence (ev1_r1) cannot be linked when reviewing v2 submission!
    stale_link = aud_c.post(
        f"/api/v1/audits/{audit_id}/rules/rule_mr_1/decision",
        json={
            "decision_type": "manual_decision",
            "final_outcome": "pass",
            "reason": "Stale v1 evidence link",
            "linked_evidence_ids": [ev1_r1],
        },
        headers=csrf_headers(aud_csrf),
    )
    assert stale_link.status_code == 422

    for rid, ev2 in (("rule_mr_1", ev2_r1), ("rule_mr_2", ev2_r2)):
        assert (
            aud_c.post(
                f"/api/v1/audits/{audit_id}/rules/{rid}/decision",
                json={
                    "decision_type": "manual_decision",
                    "final_outcome": "pass",
                    "reason": "Clear in retake v2.",
                    "linked_evidence_ids": [ev2],
                },
                headers=csrf_headers(aud_csrf),
            ).status_code
            == 200
        )
    assert (
        aud_c.post(
            f"/api/v1/audits/{audit_id}/complete-review",
            json={"summary_note": "Both retake rules resolved cleanly."},
            headers=csrf_headers(aud_csrf),
        ).status_code
        == 200
    )
    app.state.engine.dispose()


def test_concurrent_workers_sharing_evidence_id_avoid_unique_violation(
    pg_test_url: str, seeded_pg, tmp_path
) -> None:
    """Prove advisory lock serialization prevents TOCTOU UniqueViolation on scalar evidence_id."""
    settings = make_test_settings(
        database_url=pg_test_url,
        storage_dir=tmp_path / "p3_shared_ev_storage",
        environment="test",
    )
    create_active_account(
        settings,
        user_id="usr_admin_se",
        email="admin.se@voltra.example",
        full_name="Admin SE",
        role="ADMIN",
        password="AdminPassword123!",
    )
    create_active_account(
        settings,
        user_id=CANONICAL_AUDITOR_USER_ID,
        email="aud.se@voltra.example",
        full_name="Auditor SE",
        role="AUDITOR",
        password="AuditorPassword123!",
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
    dealer_c = TestClient(app)
    admin_csrf = login_client(admin_c, email="admin.se@voltra.example", password="AdminPassword123!")
    dealer_csrf = login_client(dealer_c, email="dealer.s17@voltra.example", password="DealerPassword123!")

    # Create 2-rule checklist & assign audit
    admin_c.post(
        "/api/v1/admin/checklists",
        json={"checklist_id": "chk_se_2", "version": "1.0.0", "title": "Shared Ev Check"},
        headers=csrf_headers(admin_csrf),
    )
    for idx, rid in enumerate(("rule_se_1", "rule_se_2"), start=1):
        admin_c.post(
            "/api/v1/admin/checklists/chk_se_2/versions/1.0.0/rules",
            json={
                "rule_id": rid,
                "title": f"SE {idx}",
                "category": "ops",
                "criterion": "Crit",
                "required_view": "View",
                "weight": 2,
                "severity": "minor",
                "na_eligible": False,
                "reference_image_required": False,
                "display_order": idx,
            },
            headers=csrf_headers(admin_csrf),
        )
    admin_c.post(
        "/api/v1/admin/checklists/chk_se_2/versions/1.0.0/publish",
        headers=csrf_headers(admin_csrf),
    )
    audit_id = admin_c.post(
        "/api/v1/audits",
        json={
            "outlet_id": CANONICAL_OUTLET_ID,
            "checklist_id": "chk_se_2",
            "checklist_version": "1.0.0",
            "assigned_auditor_user_id": CANONICAL_AUDITOR_USER_ID,
            "due_at": (datetime.now(timezone.utc) + timedelta(days=2)).isoformat().replace("+00:00", "Z"),
        },
        headers=csrf_headers(admin_csrf),
    ).json()["audit_id"]

    # Upload 1 JPEG for rule_se_1 and reuse it across BOTH rules in draft -> 2 analysis_jobs sharing evidence_id
    ev_shared = dealer_c.post(
        f"/api/v1/audits/{audit_id}/evidence",
        data={"rule_id": "rule_se_1"},
        files={"file": ("shared.jpg", make_image_bytes("JPEG"), "image/jpeg")},
        headers=csrf_headers(dealer_csrf),
    ).json()["evidence_id"]
    dealer_c.put(
        f"/api/v1/audits/{audit_id}/draft",
        json={
            "rule_evidence_map": {"rule_se_1": [ev_shared], "rule_se_2": [ev_shared]},
            "na_requests": [],
        },
        headers=csrf_headers(dealer_csrf),
    )
    sub = dealer_c.post(
        f"/api/v1/audits/{audit_id}/submissions",
        json={"idempotency_key": "idem_shared_ev", "submission_type": "initial"},
        headers=csrf_headers(dealer_csrf),
    )
    assert sub.status_code == 202
    job_ids = sub.json()["analysis_job_ids"]
    assert len(job_ids) == 2

    engine = build_engine(settings)
    sf = build_session_factory(engine)
    barrier = threading.Barrier(2)

    class _SyncPassAnalyzer:
        def analyze_job(self, job: AnalysisJobInput) -> AnalysisJobResult:
            # Synchronize both workers right before simultaneous DB terminal persistence
            barrier.wait(timeout=5.0)
            return AnalysisJobResult(
                finding=ProposedFindingV2(
                    finding_id=f"fnd_sync_{job.rule_id}",
                    job_id=job.job_id,
                    audit_id=job.audit_id,
                    rule_id=job.rule_id,
                    submission_id=job.submission_id,
                    submission_version=job.submission_version,
                    evidence_ids=[ev_shared],
                    processing_status=ProcessingStatus.COMPLETED,
                    proposed_outcome=ProposedOutcome.PASS,
                    observation=f"Passed {job.rule_id}.",
                )
            )

    try:
        from auditra.services.jobs import claim_next_job

        c1 = claim_next_job(sf, lease_seconds=60)
        c2 = claim_next_job(sf, lease_seconds=60)
        assert c1 is not None and c2 is not None and isinstance(c1, ClaimedBatch2Job)

        with ThreadPoolExecutor(max_workers=2) as pool:
            r1 = pool.submit(
                execute_claimed_job,
                sf,
                c1,
                storage=app.state.storage_backend,
                analyzer=_SyncPassAnalyzer(),
                settings=settings,
            )
            r2 = pool.submit(
                execute_claimed_job,
                sf,
                c2,
                storage=app.state.storage_backend,
                analyzer=_SyncPassAnalyzer(),
                settings=settings,
            )
            assert r1.result() == "completed"
            assert r2.result() == "completed"

        with session_scope(sf) as session:
            findings = (
                session.execute(
                    select(AnalysisFinding).where(AnalysisFinding.audit_id == audit_id)
                )
                .scalars()
                .all()
            )
            assert len(findings) == 2
            scalar_links = [f.evidence_id for f in findings if f.evidence_id is not None]
            assert scalar_links == [ev_shared]
            assert all(f.evidence_ids == [ev_shared] for f in findings)
    finally:
        engine.dispose()
        app.state.engine.dispose()
