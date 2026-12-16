"""Tests for API restart recovery of pending, interrupted processing, and terminal jobs."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import threading
import time

from fastapi.testclient import TestClient
from sqlalchemy import select

from auditra.api.dependencies import get_current_user_id
from auditra.db import session_scope
from auditra.main import create_app
from auditra.models import AnalysisFinding, AuditRule, Evidence
from auditra.seed import (
    CANONICAL_AUDITOR_USER_ID,
    CANONICAL_AUDIT_ID,
    CANONICAL_DEALER_USER_ID,
    CANONICAL_RULE_ID,
)
from auditra.vision.contracts import (
    AnalysisRequest,
    ProcessingStatus,
    ProposedFinding,
    ProposedOutcome,
)
from tests.pg_helpers import make_image_bytes, make_test_settings


def _wait_for_terminal(client: TestClient, timeout: float = 5.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        resp = client.get(
            f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/{CANONICAL_RULE_ID}/finding"
        )
        assert resp.status_code == 200
        body = resp.json()
        if body["processing_status"] in {"completed", "provider_unavailable", "failed"}:
            return body
        time.sleep(0.03)
    raise AssertionError("Timed out waiting for terminal finding.")


def test_pending_work_is_recovered_on_restart_and_terminal_work_is_not_reexecuted(
    pg_test_url: str, seeded_pg, tmp_path
) -> None:
    storage_dir = tmp_path / "restart_pending_storage"
    raw_bytes = make_image_bytes("JPEG")

    # Phase 1 / pre-restart: upload with auto-dispatch disabled so job remains pending.
    settings_off = make_test_settings(
        database_url=pg_test_url,
        storage_dir=storage_dir,
        environment="test",
        analysis_auto_dispatch=False,
    )
    app_one = create_app(settings_off)
    app_one.dependency_overrides[get_current_user_id] = lambda: CANONICAL_DEALER_USER_ID
    with TestClient(app_one) as client_one:
        up = client_one.post(
            f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/{CANONICAL_RULE_ID}/evidence",
            files={"file": ("pending.jpg", raw_bytes, "image/jpeg")},
        )
        assert up.status_code == 201
        ev_id = up.json()["evidence_id"]
        # Batch 2 RBAC restricts raw advisory AI finding retrieval to AUDITOR/ADMIN.
        assert (
            client_one.get(
                f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/{CANONICAL_RULE_ID}/finding"
            ).status_code
            == 403
        )
        app_one.dependency_overrides[get_current_user_id] = lambda: CANONICAL_AUDITOR_USER_ID
        pending_finding = client_one.get(
            f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/{CANONICAL_RULE_ID}/finding"
        ).json()
        assert pending_finding["processing_status"] == "pending"
        stable_finding_id = pending_finding["finding_id"]
    app_one.state.engine.dispose()

    # Restart 1: dispatcher starts with auto-dispatch enabled and finishes pending job.
    call_count = 0

    class _CountingAnalyzer:
        def analyze(self, request: AnalysisRequest) -> ProposedFinding:
            nonlocal call_count
            call_count += 1
            return ProposedFinding(
                finding_id=f"fnd_restart_{call_count}",
                audit_id=request.audit_id,
                rule_id=request.rule_id,
                evidence_id=request.evidence_id,
                processing_status=ProcessingStatus.COMPLETED,
                proposed_outcome=ProposedOutcome.INSUFFICIENT_EVIDENCE,
                observation="Recovered pending evidence analyzed after restart.",
            )

    settings_on = make_test_settings(
        database_url=pg_test_url,
        storage_dir=storage_dir,
        environment="test",
        analysis_auto_dispatch=True,
    )
    app_two = create_app(settings_on, analyzer=_CountingAnalyzer())
    app_two.dependency_overrides[get_current_user_id] = lambda: CANONICAL_AUDITOR_USER_ID
    with TestClient(app_two) as client_two:
        completed = _wait_for_terminal(client_two)
        assert completed["finding_id"] == stable_finding_id
        assert completed["evidence_id"] == ev_id
        assert completed["processing_status"] == "completed"
        assert completed["proposed_outcome"] == "insufficient_evidence"
    app_two.state.engine.dispose()
    assert call_count == 1

    # Restart 2: terminal finding must survive and NOT be re-executed.
    app_three = create_app(settings_on, analyzer=_CountingAnalyzer())
    app_three.dependency_overrides[get_current_user_id] = lambda: CANONICAL_AUDITOR_USER_ID
    with TestClient(app_three) as client_three:
        time.sleep(0.2)
        after = client_three.get(
            f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/{CANONICAL_RULE_ID}/finding"
        ).json()
        assert after["finding_id"] == stable_finding_id
        assert after["processing_status"] == "completed"
        assert client_three.get(f"/api/v1/evidence/{ev_id}/file").content == raw_bytes
    app_three.state.engine.dispose()
    assert call_count == 1


def test_interrupted_processing_recovers_on_clean_shutdown_and_expired_lease_recovery(
    pg_test_url: str, seeded_pg, tmp_path
) -> None:
    storage_dir = tmp_path / "restart_processing_storage"
    started = threading.Event()
    never_release = threading.Event()

    class _HangingAnalyzer:
        def analyze(self, request: AnalysisRequest) -> ProposedFinding:
            started.set()
            never_release.wait(timeout=3.0)
            return ProposedFinding(
                finding_id="fnd_late",
                audit_id=request.audit_id,
                rule_id=request.rule_id,
                evidence_id=request.evidence_id,
                processing_status=ProcessingStatus.COMPLETED,
                proposed_outcome=ProposedOutcome.PASS,
                observation="Should have been interrupted.",
            )

    settings = make_test_settings(
        database_url=pg_test_url,
        storage_dir=storage_dir,
        environment="test",
        analysis_auto_dispatch=True,
    )
    app_one = create_app(settings, analyzer=_HangingAnalyzer())
    app_one.dependency_overrides[get_current_user_id] = lambda: CANONICAL_DEALER_USER_ID
    with TestClient(app_one) as client_one:
        up = client_one.post(
            f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/{CANONICAL_RULE_ID}/evidence",
            files={"file": ("interrupted.jpg", make_image_bytes("JPEG"), "image/jpeg")},
        )
        ev_id = up.json()["evidence_id"]
        assert started.wait(timeout=5.0)
        # Override dispatcher stop wait inside lifespan exit by stopping with short timeout first.
        app_one.state.analysis_dispatcher.stop(timeout=0.1)
    never_release.set()

    # Shutdown released the interrupted claim back to pending.
    with session_scope(app_one.state.session_factory) as session:
        row = session.execute(
            select(AnalysisFinding).where(AnalysisFinding.evidence_id == ev_id)
        ).scalar_one()
        assert row.processing_status == "pending"
    app_one.state.engine.dispose()

    # Also test hard-crash expired-lease recovery while leaving a fresh active lease untouched.
    with session_scope(create_app(settings).state.session_factory) as session:
        # First create an extra evidence row with an active (non-expired) lease owned by another worker.
        session.add(
            Evidence(
                evidence_id="ev_active_lease_other",
                audit_id=CANONICAL_AUDIT_ID,
                rule_id=CANONICAL_RULE_ID,
                uploaded_by=CANONICAL_DEALER_USER_ID,
                media_type="image/jpeg",
                byte_size=100,
                storage_key="ev_active_lease_other.jpg",
                sha256_hex="d" * 64,
                upload_sequence=99,
            )
        )
        session.flush()
        session.add(
            AnalysisFinding(
                finding_id="fnd_active_lease_other",
                evidence_id="ev_active_lease_other",
                audit_id=CANONICAL_AUDIT_ID,
                rule_id=CANONICAL_RULE_ID,
                processing_status="processing",
                proposed_outcome=None,
                observation="Owned by another active worker.",
                advisory_only=True,
                claim_token="other_live_worker_token",
                attempt_count=1,
                processing_started_at=datetime.now(timezone.utc),
                lease_expires_at=datetime.now(timezone.utc) + timedelta(minutes=10),
            )
        )
        # Simulate ev_id stuck in processing with an EXPIRED lease (hard crash).
        crashed_row = session.execute(
            select(AnalysisFinding).where(AnalysisFinding.evidence_id == ev_id)
        ).scalar_one()
        crashed_row.processing_status = "processing"
        crashed_row.claim_token = "crashed_worker_token"
        crashed_row.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=10)

    class _RecoveryAnalyzer:
        def analyze(self, request: AnalysisRequest) -> ProposedFinding:
            assert request.evidence_id == ev_id
            return ProposedFinding(
                finding_id="fnd_recovered",
                audit_id=request.audit_id,
                rule_id=request.rule_id,
                evidence_id=request.evidence_id,
                processing_status=ProcessingStatus.COMPLETED,
                proposed_outcome=ProposedOutcome.PASS,
                observation="Recovered expired-lease job after restart.",
            )

    app_two = create_app(settings, analyzer=_RecoveryAnalyzer())
    app_two.dependency_overrides[get_current_user_id] = lambda: CANONICAL_AUDITOR_USER_ID
    with TestClient(app_two) as client_two:
        recovered = _wait_for_terminal(client_two)
        assert recovered["evidence_id"] == ev_id
        assert recovered["processing_status"] == "completed"
        assert recovered["proposed_outcome"] == "pass"

        # Active future-lease claim owned by another worker was NOT stolen.
        with session_scope(app_two.state.session_factory) as session:
            other = session.get(AnalysisFinding, "fnd_active_lease_other")
            assert other is not None
            assert other.processing_status == "processing"
            assert other.claim_token == "other_live_worker_token"
    app_two.state.engine.dispose()


def test_lifespan_handles_unreachable_database_gracefully_and_preserves_health_endpoints(
    tmp_path,
) -> None:
    unreachable = make_test_settings(
        database_url="postgresql+psycopg://auditra:secret_pw@127.0.0.1:1/nonexistent_db",
        storage_dir=tmp_path / "unreachable_storage",
        environment="test",
        analysis_auto_dispatch=True,
    )
    app = create_app(unreachable)
    with TestClient(app) as client:
        live = client.get("/health/live")
        ready = client.get("/health/ready")
        assert live.status_code == 200
        assert ready.status_code == 503
        assert "secret_pw" not in ready.text
    app.state.engine.dispose()
