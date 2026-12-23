"""Batch 2 tests for PostgreSQL analysis_jobs worker claiming, retries, fencing, lease recovery, and standalone CLI."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import os
import subprocess
import sys

from fastapi.testclient import TestClient
from sqlalchemy import select, update

from auditra.db import build_engine, build_session_factory, session_scope
from auditra.main import create_app
from auditra.models import AnalysisFinding, AnalysisJob
from auditra.seed import CANONICAL_AUDIT_ID, CANONICAL_DEALER_USER_ID, CANONICAL_RULE_ID
from auditra.services.jobs import ClaimedBatch2Job, claim_next_job, execute_claimed_job
from auditra.services.vision_boundary import (
    AnalysisJobInput,
    AnalysisJobResult,
    BoundingRegion,
    ProposedFindingV2,
)
from auditra.vision.contracts import ProcessingStatus, ProposedOutcome
from auditra.worker import AnalysisWorker
from tests.b2_helpers import create_active_account, csrf_headers, login_client
from tests.pg_helpers import make_image_bytes, make_test_settings


def _seed_submitted_job(pg_test_url: str, tmp_path) -> tuple:
    settings = make_test_settings(
        database_url=pg_test_url,
        storage_dir=tmp_path / "worker_storage",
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
    dealer_c.post(
        f"/api/v1/audits/{CANONICAL_AUDIT_ID}/evidence",
        data={"rule_id": CANONICAL_RULE_ID},
        files={"file": ("counter.jpg", make_image_bytes("JPEG"), "image/jpeg")},
        headers=csrf_headers(csrf),
    )
    sub = dealer_c.post(
        f"/api/v1/audits/{CANONICAL_AUDIT_ID}/submissions",
        json={"idempotency_key": "idem_wrk_1", "submission_type": "initial"},
        headers=csrf_headers(csrf),
    )
    assert sub.status_code == 202
    job_id = sub.json()["analysis_job_ids"][0]
    ev_id = dealer_c.get(f"/api/v1/audits/{CANONICAL_AUDIT_ID}").json()["rules"][0]["latest_evidence_id"]
    return settings, app, job_id, ev_id


def test_worker_bounded_retries_and_terminal_non_retryable_taxonomy(
    pg_test_url: str, seeded_pg, tmp_path
) -> None:
    settings, app, job_id, ev_id = _seed_submitted_job(pg_test_url, tmp_path)
    # Use 0s backoff in test so scheduled retries become immediately eligible
    settings = settings.model_copy(update={"worker_retry_backoff_seconds": 0, "worker_max_attempts": 3})

    engine = build_engine(settings)
    sf = build_session_factory(engine)
    attempts = 0

    class _FlakyTimeoutThenPass:
        def analyze_job(self, job: AnalysisJobInput) -> AnalysisJobResult:
            nonlocal attempts
            attempts += 1
            if attempts < 3:
                return AnalysisJobResult(
                    finding=ProposedFindingV2(
                        finding_id=f"fnd_retry_{attempts}",
                        job_id=job.job_id,
                        audit_id=job.audit_id,
                        rule_id=job.rule_id,
                        submission_id=job.submission_id,
                        submission_version=job.submission_version,
                        evidence_ids=[e.evidence_id for e in job.evidence_items],
                        processing_status=ProcessingStatus.PROVIDER_UNAVAILABLE,
                        proposed_outcome=None,
                        observation=f"Transient timeout attempt {attempts}.",
                        advisory_only=True,
                    ),
                    error_code="timeout",
                    retryable=True,
                )
            return AnalysisJobResult(
                finding=ProposedFindingV2(
                    finding_id="fnd_ok_final",
                    job_id=job.job_id,
                    audit_id=job.audit_id,
                    rule_id=job.rule_id,
                    submission_id=job.submission_id,
                    submission_version=job.submission_version,
                    evidence_ids=[e.evidence_id for e in job.evidence_items],
                    processing_status=ProcessingStatus.COMPLETED,
                    proposed_outcome=ProposedOutcome.PASS,
                    observation="Passed on attempt 3.",
                    bounding_regions=[
                        BoundingRegion(
                            evidence_id=ev_id,
                            label="counter_surface",
                            x_min=0.0,
                            y_min=0.0,
                            x_max=0.9,
                            y_max=0.9,
                        )
                    ],
                    advisory_only=True,
                    model_name="mock-v2",
                    prompt_version="b2-test",
                ),
            )

    try:
        worker = AnalysisWorker(
            session_factory=sf,
            storage=app.state.storage_backend,
            analyzer=_FlakyTimeoutThenPass(),
            settings=settings,
        )
        assert worker.run_once() == "retry_scheduled"
        assert worker.run_once() == "retry_scheduled"
        assert worker.run_once() == "completed"
        assert worker.run_once() is None
        assert attempts == 3

        with session_scope(sf) as session:
            job = session.get(AnalysisJob, job_id)
            assert job is not None
            assert job.status == "completed"
            assert job.attempt_count == 3
            finding = session.execute(
                select(AnalysisFinding).where(AnalysisFinding.job_id == job_id)
            ).scalar_one()
            assert finding.proposed_outcome == "pass"
            assert finding.bounding_regions[0]["evidence_id"] == ev_id
    finally:
        engine.dispose()
        app.state.engine.dispose()


def test_worker_fencing_lease_recovery_non_retryable_and_unauthorized_evidence_rejection(
    pg_test_url: str, seeded_pg, tmp_path
) -> None:
    settings, app, job_id, _ev_id = _seed_submitted_job(pg_test_url, tmp_path)
    engine = build_engine(settings)
    sf = build_session_factory(engine)
    try:
        # Claim job 1 and simulate expired lease before worker 2 reclaims it cleanly
        c1 = claim_next_job(sf, lease_seconds=60)
        assert c1 is not None
        with session_scope(sf) as session:
            session.execute(
                update(AnalysisJob)
                .where(AnalysisJob.job_id == job_id)
                .values(lease_expires_at=datetime.now(timezone.utc) - timedelta(seconds=10))
            )

        c2 = claim_next_job(sf, lease_seconds=60)
        assert c2 is not None and c2.claim_token != c1.claim_token

        # Stale worker c1 finishes -> MUST be fenced as "stale" without overwriting c2!
        class _AnyPass:
            def analyze_job(self, job: AnalysisJobInput) -> AnalysisJobResult:
                return AnalysisJobResult(
                    finding=ProposedFindingV2(
                        finding_id="fnd_stale",
                        job_id=job.job_id,
                        audit_id=job.audit_id,
                        rule_id=job.rule_id,
                        submission_id=job.submission_id,
                        submission_version=job.submission_version,
                        evidence_ids=[e.evidence_id for e in job.evidence_items],
                        processing_status=ProcessingStatus.COMPLETED,
                        proposed_outcome=ProposedOutcome.FAIL,
                        observation="Stale result.",
                    )
                )

        assert (
            execute_claimed_job(
                sf, c1, storage=app.state.storage_backend, analyzer=_AnyPass(), settings=settings
            )
            == "stale"
        )

        # c2 returns unauthorized evidence_id -> rejected as terminal FAILED (0 retries)
        class _UnauthorizedEv:
            def analyze_job(self, job: AnalysisJobInput) -> AnalysisJobResult:
                return AnalysisJobResult(
                    finding=ProposedFindingV2(
                        finding_id="fnd_bad_ev",
                        job_id=job.job_id,
                        audit_id=job.audit_id,
                        rule_id=job.rule_id,
                        submission_id=job.submission_id,
                        submission_version=job.submission_version,
                        evidence_ids=["ev_cross_audit_spoof"],
                        processing_status=ProcessingStatus.COMPLETED,
                        proposed_outcome=ProposedOutcome.PASS,
                        observation="Spoofed evidence id.",
                    )
                )

        assert (
            execute_claimed_job(
                sf,
                c2,
                storage=app.state.storage_backend,
                analyzer=_UnauthorizedEv(),
                settings=settings,
            )
            == "failed"
        )

        with session_scope(sf) as session:
            job = session.get(AnalysisJob, job_id)
            assert job is not None
            assert job.status == "failed"
            assert job.retryable is False
            assert job.error_code == "invalid_evidence_ref"
            finding = session.execute(
                select(AnalysisFinding).where(AnalysisFinding.job_id == job_id)
            ).scalar_one()
            assert finding.proposed_outcome is None

        # Run real standalone `python -m auditra.worker --once` CLI subprocess on a queued job
        with session_scope(sf) as session:
            session.execute(
                update(AnalysisJob)
                .where(AnalysisJob.job_id == job_id)
                .values(status="pending", attempt_count=0, completed_at=None, error_code=None)
            )
        proc = subprocess.run(
            [sys.executable, "-m", "auditra.worker", "--once"],
            capture_output=True,
            text=True,
            env={
                **os.environ,
                "AUDITRA_DATABASE_URL": pg_test_url,
                "AUDITRA_EVIDENCE_STORAGE_DIR": str(settings.evidence_storage_dir),
                "AUDITRA_GEMINI_API_KEY": "",
                "AUDITRA_ENVIRONMENT": "test",
            },
            check=False,
        )
        assert proc.returncode == 0, proc.stderr
        with session_scope(sf) as session:
            job_after_cli = session.get(AnalysisJob, job_id)
            assert job_after_cli is not None
            assert job_after_cli.status == "provider_unavailable"
            assert job_after_cli.retryable is False
            assert job_after_cli.attempt_count == 1
    finally:
        engine.dispose()
        app.state.engine.dispose()
