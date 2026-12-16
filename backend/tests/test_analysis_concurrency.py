"""PostgreSQL concurrency, claiming, stale-lease, and out-of-order completion tests."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import threading
import time

from fastapi.testclient import TestClient
from sqlalchemy import select

from auditra.api.dependencies import get_current_user_id
from auditra.db import build_engine, build_session_factory, session_scope
from auditra.main import create_app
from auditra.models import AnalysisFinding, AuditRule
from auditra.seed import (
    CANONICAL_AUDITOR_USER_ID,
    CANONICAL_AUDIT_ID,
    CANONICAL_DEALER_USER_ID,
    CANONICAL_RULE_ID,
)
from auditra.services.analysis import (
    TerminalAnalysisOutcome,
    claim_next_analysis_job,
    persist_terminal_outcome,
)
from auditra.vision.contracts import (
    AnalysisRequest,
    ProcessingStatus,
    ProposedFinding,
    ProposedOutcome,
)
from tests.pg_helpers import make_image_bytes, make_test_settings


def _wait_finding(client: TestClient) -> dict:
    # Batch 2 RBAC restricts raw advisory AI finding inspection to AUDITOR/ADMIN.
    previous_override = client.app.dependency_overrides.get(get_current_user_id)
    client.app.dependency_overrides[get_current_user_id] = lambda: CANONICAL_AUDITOR_USER_ID
    try:
        resp = client.get(
            f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/{CANONICAL_RULE_ID}/finding"
        )
        assert resp.status_code == 200
        return resp.json()
    finally:
        if previous_override is not None:
            client.app.dependency_overrides[get_current_user_id] = previous_override
        else:
            client.app.dependency_overrides.pop(get_current_user_id, None)


def _wait_evidence_terminal(
    session_factory, evidence_id: str, timeout: float = 5.0
) -> AnalysisFinding:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with session_scope(session_factory) as session:
            row = session.execute(
                select(AnalysisFinding).where(AnalysisFinding.evidence_id == evidence_id)
            ).scalar_one()
            if row.processing_status in {"completed", "provider_unavailable", "failed"}:
                return row
        time.sleep(0.03)
    raise AssertionError(f"Timed out waiting for terminal finding on {evidence_id}")


def test_skip_locked_prevents_duplicate_claims_across_concurrent_workers(
    pg_test_url: str, seeded_pg, tmp_path
) -> None:
    settings = make_test_settings(
        database_url=pg_test_url,
        storage_dir=tmp_path / "claim_storage",
        environment="test",
        analysis_auto_dispatch=False,
    )
    app = create_app(settings)
    app.dependency_overrides[get_current_user_id] = lambda: CANONICAL_DEALER_USER_ID
    client = TestClient(app)

    uploaded_ids = []
    for idx in range(4):
        resp = client.post(
            f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/{CANONICAL_RULE_ID}/evidence",
            files={"file": (f"p_{idx}.jpg", make_image_bytes("JPEG"), "image/jpeg")},
        )
        assert resp.status_code == 201
        uploaded_ids.append(resp.json()["evidence_id"])

    barrier = threading.Barrier(6)

    def _claim_worker(_i: int) -> str | None:
        barrier.wait(timeout=5.0)
        job = claim_next_analysis_job(app.state.session_factory, lease_seconds=60)
        return job.evidence_id if job else None

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(_claim_worker, range(6)))

    claimed_ids = [ev for ev in results if ev is not None]
    assert len(claimed_ids) == 4
    assert set(claimed_ids) == set(uploaded_ids)
    app.state.engine.dispose()


def test_stale_worker_claim_cannot_overwrite_newer_attempt_result(
    pg_test_url: str, seeded_pg, tmp_path
) -> None:
    settings = make_test_settings(
        database_url=pg_test_url,
        storage_dir=tmp_path / "stale_claim",
        environment="test",
        analysis_auto_dispatch=False,
    )
    app = create_app(settings)
    app.dependency_overrides[get_current_user_id] = lambda: CANONICAL_DEALER_USER_ID
    client = TestClient(app)

    up = client.post(
        f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/{CANONICAL_RULE_ID}/evidence",
        files={"file": ("stale.jpg", make_image_bytes("JPEG"), "image/jpeg")},
    )
    ev_id = up.json()["evidence_id"]

    stale_job = claim_next_analysis_job(
        app.state.session_factory, lease_seconds=60, preferred_evidence_id=ev_id
    )
    assert stale_job is not None

    # Simulate lease expiration before stale worker finishes.
    with session_scope(app.state.session_factory) as session:
        finding = session.get(AnalysisFinding, stale_job.finding_id)
        assert finding is not None
        finding.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=5)

    reclaimed_job = claim_next_analysis_job(
        app.state.session_factory, lease_seconds=60, preferred_evidence_id=ev_id
    )
    assert reclaimed_job is not None
    assert reclaimed_job.claim_token != stale_job.claim_token

    # Newer worker finishes and commits PASS.
    assert persist_terminal_outcome(
        app.state.session_factory,
        reclaimed_job,
        TerminalAnalysisOutcome(
            processing_status=ProcessingStatus.COMPLETED,
            proposed_outcome=ProposedOutcome.PASS,
            observation="Reclaimed attempt succeeded.",
            provider_finding_id="fnd_reclaimed",
        ),
    )

    # Stale worker attempts to write FAIL with expired claim_token -> rejected!
    assert (
        persist_terminal_outcome(
            app.state.session_factory,
            stale_job,
            TerminalAnalysisOutcome(
                processing_status=ProcessingStatus.COMPLETED,
                proposed_outcome=ProposedOutcome.FAIL,
                observation="Stale worker must not overwrite.",
                provider_finding_id="fnd_stale",
            ),
        )
        is False
    )

    with session_scope(app.state.session_factory) as session:
        final_row = session.get(AnalysisFinding, stale_job.finding_id)
        assert final_row is not None
        assert final_row.processing_status == "completed"
        assert final_row.proposed_outcome == "pass"
        assert final_row.observation == "Reclaimed attempt succeeded."
        assert final_row.attempt_count == 2
    app.state.engine.dispose()


def test_out_of_order_completion_overlapping_execution_keeps_latest_evidence_authoritative(
    pg_test_url: str, seeded_pg, tmp_path
) -> None:
    """Verify A starts first, B finishes first, A finishes after B, and B stays current."""
    a_started = threading.Event()
    a_release = threading.Event()
    b_finished = threading.Event()
    ev_a_holder: list[str] = []
    ev_b_holder: list[str] = []

    class _OutOfOrderAnalyzer:
        def analyze(self, request: AnalysisRequest) -> ProposedFinding:
            if ev_a_holder and request.evidence_id == ev_a_holder[0]:
                a_started.set()
                assert a_release.wait(timeout=5.0)
                return ProposedFinding(
                    finding_id="fnd_a_late",
                    audit_id=request.audit_id,
                    rule_id=request.rule_id,
                    evidence_id=request.evidence_id,
                    processing_status=ProcessingStatus.COMPLETED,
                    proposed_outcome=ProposedOutcome.FAIL,
                    observation="Older upload A failed visually after B completed.",
                )
            b_finished.set()
            return ProposedFinding(
                finding_id="fnd_b_fast",
                audit_id=request.audit_id,
                rule_id=request.rule_id,
                evidence_id=request.evidence_id,
                processing_status=ProcessingStatus.COMPLETED,
                proposed_outcome=ProposedOutcome.PASS,
                observation="Latest upload B passed first.",
            )

    settings = make_test_settings(
        database_url=pg_test_url,
        storage_dir=tmp_path / "ooo_storage",
        environment="test",
        analysis_auto_dispatch=True,
        analysis_worker_count=2,
    )
    app = create_app(settings, analyzer=_OutOfOrderAnalyzer())
    app.dependency_overrides[get_current_user_id] = lambda: CANONICAL_DEALER_USER_ID

    bytes_a = make_image_bytes("JPEG", color=(180, 20, 20))
    bytes_b = make_image_bytes("PNG", color=(20, 180, 20))

    with TestClient(app) as client:
        resp_a = client.post(
            f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/{CANONICAL_RULE_ID}/evidence",
            files={"file": ("a.jpg", bytes_a, "image/jpeg")},
        )
        assert resp_a.status_code == 201
        ev_a = resp_a.json()["evidence_id"]
        ev_a_holder.append(ev_a)
        assert a_started.wait(timeout=5.0)

        # Upload B while A is actively blocked in inference (non-blocking upload!).
        resp_b = client.post(
            f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/{CANONICAL_RULE_ID}/evidence",
            files={"file": ("b.png", bytes_b, "image/png")},
        )
        assert resp_b.status_code == 201
        ev_b = resp_b.json()["evidence_id"]
        ev_b_holder.append(ev_b)

        assert b_finished.wait(timeout=5.0)
        b_row = _wait_evidence_terminal(app.state.session_factory, ev_b)
        assert b_row.processing_status == "completed"
        assert b_row.proposed_outcome == "pass"

        # Now release A so A completes AFTER B.
        a_release.set()
        a_row = _wait_evidence_terminal(app.state.session_factory, ev_a)
        assert a_row.processing_status == "completed"
        assert a_row.proposed_outcome == "fail"

        app.dependency_overrides[get_current_user_id] = lambda: CANONICAL_AUDITOR_USER_ID
        current_finding = _wait_finding(client)
        assert current_finding["evidence_id"] == ev_b
        assert current_finding["proposed_outcome"] == "pass"
        assert current_finding["observation"] == "Latest upload B passed first."

        audit_body = client.get(f"/api/v1/audits/{CANONICAL_AUDIT_ID}").json()
        assert audit_body["rules"][0]["latest_evidence_id"] == ev_b

        assert client.get(f"/api/v1/evidence/{ev_a}/file").content == bytes_a
        assert client.get(f"/api/v1/evidence/{ev_b}/file").content == bytes_b
    app.state.engine.dispose()


def test_out_of_order_provider_unavailable_and_processing_combinations(
    pg_test_url: str, seeded_pg, tmp_path
) -> None:
    """Cover A unavailable after B, B unavailable while A passes, and A finishing while B processes."""
    a_started = threading.Event()
    a_release = threading.Event()
    b_started = threading.Event()
    b_release = threading.Event()
    modes: dict[str, str] = {}

    class _ScenarioAnalyzer:
        def analyze(self, request: AnalysisRequest) -> ProposedFinding:
            role = modes[request.evidence_id]
            if role == "a_late_unavail":
                a_started.set()
                assert a_release.wait(timeout=5.0)
                return ProposedFinding(
                    finding_id="fnd_a_u",
                    audit_id=request.audit_id,
                    rule_id=request.rule_id,
                    evidence_id=request.evidence_id,
                    processing_status=ProcessingStatus.PROVIDER_UNAVAILABLE,
                    proposed_outcome=None,
                    observation="Provider unavailable on older A.",
                )
            if role == "b_fast_pass":
                return ProposedFinding(
                    finding_id="fnd_b_p",
                    audit_id=request.audit_id,
                    rule_id=request.rule_id,
                    evidence_id=request.evidence_id,
                    processing_status=ProcessingStatus.COMPLETED,
                    proposed_outcome=ProposedOutcome.PASS,
                    observation="B passed.",
                )
            if role == "a_fast_pass":
                return ProposedFinding(
                    finding_id="fnd_a_p",
                    audit_id=request.audit_id,
                    rule_id=request.rule_id,
                    evidence_id=request.evidence_id,
                    processing_status=ProcessingStatus.COMPLETED,
                    proposed_outcome=ProposedOutcome.PASS,
                    observation="A passed while B was processing/unavailable.",
                )
            if role == "b_slow_unavail":
                b_started.set()
                assert b_release.wait(timeout=5.0)
                return ProposedFinding(
                    finding_id="fnd_b_u",
                    audit_id=request.audit_id,
                    rule_id=request.rule_id,
                    evidence_id=request.evidence_id,
                    processing_status=ProcessingStatus.PROVIDER_UNAVAILABLE,
                    proposed_outcome=None,
                    observation="Provider unavailable on latest B.",
                )
            raise AssertionError(f"Unexpected role {role}")

    settings = make_test_settings(
        database_url=pg_test_url,
        storage_dir=tmp_path / "ooo_combos",
        environment="test",
        analysis_auto_dispatch=False,
        analysis_worker_count=2,
    )
    app = create_app(settings, analyzer=_ScenarioAnalyzer())
    app.dependency_overrides[get_current_user_id] = lambda: CANONICAL_DEALER_USER_ID
    client = TestClient(app)

    # Case 1: A becomes provider_unavailable after B completes -> B remains current.
    ev_a1 = client.post(
        f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/{CANONICAL_RULE_ID}/evidence",
        files={"file": ("a1.jpg", make_image_bytes("JPEG"), "image/jpeg")},
    ).json()["evidence_id"]
    modes[ev_a1] = "a_late_unavail"

    ev_b1 = client.post(
        f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/{CANONICAL_RULE_ID}/evidence",
        files={"file": ("b1.jpg", make_image_bytes("JPEG"), "image/jpeg")},
    ).json()["evidence_id"]
    modes[ev_b1] = "b_fast_pass"

    app.state.analysis_dispatcher.start()
    try:
        assert a_started.wait(timeout=5.0)
        _wait_evidence_terminal(app.state.session_factory, ev_b1)
        a_release.set()
        _wait_evidence_terminal(app.state.session_factory, ev_a1)

        f1 = _wait_finding(client)
        assert f1["evidence_id"] == ev_b1
        assert f1["processing_status"] == "completed"
        assert f1["proposed_outcome"] == "pass"

        # Case 2: A passes while B is still processing, then B finishes provider_unavailable -> B stays current.
        ev_a2 = client.post(
            f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/{CANONICAL_RULE_ID}/evidence",
            files={"file": ("a2.jpg", make_image_bytes("JPEG"), "image/jpeg")},
        ).json()["evidence_id"]
        modes[ev_a2] = "a_fast_pass"

        ev_b2 = client.post(
            f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/{CANONICAL_RULE_ID}/evidence",
            files={"file": ("b2.jpg", make_image_bytes("JPEG"), "image/jpeg")},
        ).json()["evidence_id"]
        modes[ev_b2] = "b_slow_unavail"

        assert b_started.wait(timeout=5.0)
        _wait_evidence_terminal(app.state.session_factory, ev_a2)
        during_b = _wait_finding(client)
        assert during_b["evidence_id"] == ev_b2
        assert during_b["processing_status"] == "processing"
        assert during_b["proposed_outcome"] is None

        b_release.set()
        _wait_evidence_terminal(app.state.session_factory, ev_b2)
        after_b = _wait_finding(client)
        assert after_b["evidence_id"] == ev_b2
        assert after_b["processing_status"] == "provider_unavailable"
        assert after_b["proposed_outcome"] is None
    finally:
        a_release.set()
        b_release.set()
        app.state.analysis_dispatcher.stop()
        app.state.engine.dispose()
