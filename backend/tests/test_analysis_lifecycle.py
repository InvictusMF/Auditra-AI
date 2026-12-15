"""Phase 2 integration tests for analysis lifecycle, outcomes, and failure handling."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace
from typing import Any

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from auditra.api.dependencies import get_current_user_id
from auditra.config import Settings
from auditra.db import build_engine, build_session_factory, session_scope
from auditra.main import create_app
from auditra.models import AnalysisFinding
from auditra.seed import (
    CANONICAL_AUDITOR_USER_ID,
    CANONICAL_AUDIT_ID,
    CANONICAL_DEALER_USER_ID,
    CANONICAL_RULE_ID,
)
from auditra.services.analysis import (
    claim_next_analysis_job,
    execute_claimed_job,
)
from auditra.services.storage import EvidenceStorage
from auditra.vision.contracts import (
    AnalysisRequest,
    ProcessingStatus,
    ProposedFinding,
    ProposedOutcome,
)
from auditra.vision.gemini import GeminiVisionAnalyzer
from tests.pg_helpers import make_image_bytes, make_test_settings


def _wait_for_finding_status(
    client: TestClient,
    expected_statuses: set[str],
    *,
    timeout: float = 5.0,
) -> dict[str, Any]:
    # Batch 2 RBAC restricts raw advisory AI findings to AUDITOR/ADMIN (DEALER receives 403).
    previous_override = client.app.dependency_overrides.get(get_current_user_id)
    client.app.dependency_overrides[get_current_user_id] = lambda: CANONICAL_AUDITOR_USER_ID
    try:
        deadline = time.monotonic() + timeout
        last_body: dict[str, Any] = {}
        while time.monotonic() < deadline:
            resp = client.get(
                f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/{CANONICAL_RULE_ID}/finding"
            )
            assert resp.status_code == 200
            last_body = resp.json()
            if last_body["processing_status"] in expected_statuses:
                return last_body
            time.sleep(0.03)
        raise AssertionError(
            f"Timed out waiting for finding status in {expected_statuses}; last={last_body}"
        )
    finally:
        if previous_override is not None:
            client.app.dependency_overrides[get_current_user_id] = previous_override
        else:
            client.app.dependency_overrides.pop(get_current_user_id, None)


def test_upload_dispatches_background_analysis_transitions_and_preserves_finding_id(
    pg_test_url: str, seeded_pg, tmp_path
) -> None:
    started = threading.Event()
    release = threading.Event()
    captured_requests: list[AnalysisRequest] = []

    class _ControlledAnalyzer:
        def analyze(self, request: AnalysisRequest) -> ProposedFinding:
            captured_requests.append(request)
            started.set()
            assert release.wait(timeout=5.0)
            return ProposedFinding(
                finding_id="fnd_adapter_generated_1",
                audit_id=request.audit_id,
                rule_id=request.rule_id,
                evidence_id=request.evidence_id,
                processing_status=ProcessingStatus.COMPLETED,
                proposed_outcome=ProposedOutcome.PASS,
                observation="Checkout counter and customer approach are clear.",
                advisory_only=True,
            )

    settings = make_test_settings(
        database_url=pg_test_url,
        storage_dir=tmp_path / "lifecycle_storage",
        environment="test",
        analysis_auto_dispatch=True,
    )
    app = create_app(settings, analyzer=_ControlledAnalyzer())
    app.dependency_overrides[get_current_user_id] = lambda: CANONICAL_DEALER_USER_ID

    raw_bytes = make_image_bytes("JPEG", size=(64, 48))
    with TestClient(app) as client:
        upload_resp = client.post(
            f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/{CANONICAL_RULE_ID}/evidence",
            files={"file": ("counter.jpg", raw_bytes, "image/jpeg")},
        )
        assert upload_resp.status_code == 201
        receipt = upload_resp.json()
        assert receipt["processing_status"] == "pending"
        ev_id = receipt["evidence_id"]

        assert started.wait(timeout=5.0)

        app.dependency_overrides[get_current_user_id] = lambda: CANONICAL_AUDITOR_USER_ID
        processing_body = _wait_for_finding_status(client, {"processing"})
        stable_finding_id = processing_body["finding_id"]
        assert processing_body["evidence_id"] == ev_id
        assert processing_body["proposed_outcome"] is None
        assert processing_body["advisory_only"] is True

        # Private file retrieval continues working while inference is in progress.
        file_resp = client.get(f"/api/v1/evidence/{ev_id}/file")
        assert file_resp.status_code == 200
        assert file_resp.content == raw_bytes

        release.set()
        completed_body = _wait_for_finding_status(client, {"completed"})
        assert completed_body == {
            "finding_id": stable_finding_id,
            "audit_id": CANONICAL_AUDIT_ID,
            "rule_id": CANONICAL_RULE_ID,
            "evidence_id": ev_id,
            "processing_status": "completed",
            "proposed_outcome": "pass",
            "observation": "Checkout counter and customer approach are clear.",
            "advisory_only": True,
        }

    assert len(captured_requests) == 1
    req = captured_requests[0]
    assert req.image_bytes == raw_bytes
    assert req.media_type == "image/jpeg"
    assert req.audit_id == CANONICAL_AUDIT_ID
    assert req.rule_id == CANONICAL_RULE_ID
    assert req.evidence_id == ev_id
    assert "customer approach path" in req.rule_criterion
    assert "Full checkout counter" in req.required_view

    engine = build_engine(settings)
    try:
        with session_scope(build_session_factory(engine)) as session:
            row = session.get(AnalysisFinding, stable_finding_id)
            assert row is not None
            assert row.provider_finding_id == "fnd_adapter_generated_1"
            assert row.attempt_count == 1
            assert row.claim_token is None
            assert row.completed_at is not None
    finally:
        engine.dispose()
        app.state.engine.dispose()


@pytest.mark.parametrize(
    ("outcome", "observation"),
    [
        (ProposedOutcome.PASS, "Counter and customer approach are unobstructed."),
        (ProposedOutcome.FAIL, "Cardboard boxes block the customer approach."),
        (ProposedOutcome.INSUFFICIENT_EVIDENCE, "Photo omits the floor approach path."),
        (ProposedOutcome.NEEDS_REVIEW, "Glare obscures whether an item rests on the path."),
    ],
)
def test_all_four_visual_outcomes_persist_cleanly(
    pg_test_url: str, seeded_pg, tmp_path, outcome: ProposedOutcome, observation: str
) -> None:
    class _OutcomeAnalyzer:
        def analyze(self, request: AnalysisRequest) -> ProposedFinding:
            return ProposedFinding(
                finding_id="fnd_provider_test",
                audit_id=request.audit_id,
                rule_id=request.rule_id,
                evidence_id=request.evidence_id,
                processing_status=ProcessingStatus.COMPLETED,
                proposed_outcome=outcome,
                observation=observation,
                advisory_only=True,
            )

    settings = make_test_settings(
        database_url=pg_test_url,
        storage_dir=tmp_path / f"outcome_{outcome.value}",
        environment="test",
        analysis_auto_dispatch=True,
    )
    app = create_app(settings, analyzer=_OutcomeAnalyzer())
    app.dependency_overrides[get_current_user_id] = lambda: CANONICAL_DEALER_USER_ID

    with TestClient(app) as client:
        up = client.post(
            f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/{CANONICAL_RULE_ID}/evidence",
            files={"file": ("counter.png", make_image_bytes("PNG"), "image/png")},
        )
        assert up.status_code == 201
        ev_id = up.json()["evidence_id"]

        finding = _wait_for_finding_status(client, {"completed"})
        assert finding["evidence_id"] == ev_id
        assert finding["proposed_outcome"] == outcome.value
        assert finding["observation"] == observation
        assert finding["advisory_only"] is True
    app.state.engine.dispose()


def test_real_gemini_adapter_without_key_persists_provider_unavailable_and_preserves_evidence(
    pg_test_url: str, seeded_pg, tmp_path
) -> None:
    settings = Settings(
        environment="test",
        database_url=pg_test_url,
        evidence_storage_dir=tmp_path / "no_key_storage",
        analysis_auto_dispatch=True,
        analysis_poll_interval_seconds=0.05,
        gemini_api_key=None,
    )
    # Default runtime wiring uses GeminiVisionAnalyzer(settings=settings)
    app = create_app(settings)
    app.dependency_overrides[get_current_user_id] = lambda: CANONICAL_DEALER_USER_ID

    raw_bytes = make_image_bytes("JPEG")
    with TestClient(app) as client:
        up = client.post(
            f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/{CANONICAL_RULE_ID}/evidence",
            files={"file": ("counter.jpg", raw_bytes, "image/jpeg")},
        )
        assert up.status_code == 201
        ev_id = up.json()["evidence_id"]

        finding = _wait_for_finding_status(client, {"provider_unavailable"})
        assert finding["evidence_id"] == ev_id
        assert finding["proposed_outcome"] is None
        assert finding["advisory_only"] is True
        assert "AUDITRA_GEMINI_API_KEY" in finding["observation"]

        file_resp = client.get(f"/api/v1/evidence/{ev_id}/file")
        assert file_resp.status_code == 200
        assert file_resp.content == raw_bytes
    app.state.engine.dispose()


def test_gemini_adapter_timeout_maps_to_provider_unavailable_and_preserves_evidence(
    pg_test_url: str, seeded_pg, tmp_path
) -> None:
    class _TimeoutClient:
        def __init__(self) -> None:
            self.interactions = SimpleNamespace(create=self._create)

        def _create(self, **_kwargs: Any) -> Any:
            raise TimeoutError("simulated timeout")

    settings = make_test_settings(
        database_url=pg_test_url,
        storage_dir=tmp_path / "timeout_storage",
        environment="test",
        analysis_auto_dispatch=True,
    )
    real_adapter_with_timeout = GeminiVisionAnalyzer(
        settings=settings,
        client=_TimeoutClient(),
    )
    app = create_app(settings, analyzer=real_adapter_with_timeout)
    app.dependency_overrides[get_current_user_id] = lambda: CANONICAL_DEALER_USER_ID

    raw_bytes = make_image_bytes("WEBP")
    with TestClient(app) as client:
        up = client.post(
            f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/{CANONICAL_RULE_ID}/evidence",
            files={"file": ("counter.webp", raw_bytes, "image/webp")},
        )
        assert up.status_code == 201
        ev_id = up.json()["evidence_id"]

        finding = _wait_for_finding_status(client, {"provider_unavailable"})
        assert finding["proposed_outcome"] is None
        assert "timed out" in finding["observation"].lower()
        assert client.get(f"/api/v1/evidence/{ev_id}/file").content == raw_bytes
    app.state.engine.dispose()


@pytest.mark.parametrize(
    "bad_behavior",
    [
        "exception",
        "wrong_type",
        "mismatched_evidence_id",
        "mismatched_audit_id",
        "non_terminal_pending",
        "invalid_outcome_dict",
        "empty_observation_dict",
        "mutated_advisory_false",
    ],
)
def test_invalid_analyzer_responses_and_exceptions_mark_failed_without_leaking_or_deleting_evidence(
    pg_test_url: str, seeded_pg, tmp_path, bad_behavior: str
) -> None:
    class _BadAnalyzer:
        def analyze(self, request: AnalysisRequest) -> Any:
            if bad_behavior == "exception":
                raise RuntimeError("secret_internal_token_do_not_leak")
            if bad_behavior == "wrong_type":
                return "unexpected string response"
            if bad_behavior == "mutated_advisory_false":
                mutated = ProposedFinding(
                    finding_id="fnd_mutated",
                    audit_id=request.audit_id,
                    rule_id=request.rule_id,
                    evidence_id=request.evidence_id,
                    processing_status=ProcessingStatus.COMPLETED,
                    proposed_outcome=ProposedOutcome.PASS,
                    observation="Looks valid before mutation.",
                )
                object.__setattr__(mutated, "advisory_only", False)
                return mutated
            if bad_behavior == "mismatched_evidence_id":
                return ProposedFinding(
                    finding_id="fnd_bad",
                    audit_id=request.audit_id,
                    rule_id=request.rule_id,
                    evidence_id="ev_unrelated_999",
                    processing_status=ProcessingStatus.COMPLETED,
                    proposed_outcome=ProposedOutcome.PASS,
                    observation="Wrong evidence ID.",
                )
            if bad_behavior == "mismatched_audit_id":
                return ProposedFinding(
                    finding_id="fnd_bad",
                    audit_id="aud_wrong",
                    rule_id=request.rule_id,
                    evidence_id=request.evidence_id,
                    processing_status=ProcessingStatus.COMPLETED,
                    proposed_outcome=ProposedOutcome.PASS,
                    observation="Wrong audit ID.",
                )
            if bad_behavior == "non_terminal_pending":
                return ProposedFinding(
                    finding_id="fnd_bad",
                    audit_id=request.audit_id,
                    rule_id=request.rule_id,
                    evidence_id=request.evidence_id,
                    processing_status=ProcessingStatus.PENDING,
                    proposed_outcome=None,
                    observation="Still pending.",
                )
            if bad_behavior == "invalid_outcome_dict":
                return {
                    "finding_id": "fnd_bad",
                    "audit_id": request.audit_id,
                    "rule_id": request.rule_id,
                    "evidence_id": request.evidence_id,
                    "processing_status": "completed",
                    "proposed_outcome": "approved",
                    "observation": "Unknown outcome.",
                    "advisory_only": True,
                }
            return {
                "finding_id": "fnd_bad",
                "audit_id": request.audit_id,
                "rule_id": request.rule_id,
                "evidence_id": request.evidence_id,
                "processing_status": "failed",
                "proposed_outcome": None,
                "observation": "   ",
                "advisory_only": True,
            }

    settings = make_test_settings(
        database_url=pg_test_url,
        storage_dir=tmp_path / f"bad_{bad_behavior}",
        environment="test",
        analysis_auto_dispatch=True,
    )
    app = create_app(settings, analyzer=_BadAnalyzer())
    app.dependency_overrides[get_current_user_id] = lambda: CANONICAL_DEALER_USER_ID

    raw_bytes = make_image_bytes("JPEG")
    with TestClient(app) as client:
        up = client.post(
            f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/{CANONICAL_RULE_ID}/evidence",
            files={"file": ("counter.jpg", raw_bytes, "image/jpeg")},
        )
        assert up.status_code == 201
        ev_id = up.json()["evidence_id"]

        finding = _wait_for_finding_status(client, {"failed"})
        assert finding["evidence_id"] == ev_id
        assert finding["proposed_outcome"] is None
        assert finding["advisory_only"] is True
        assert "secret_internal_token_do_not_leak" not in finding["observation"]
        assert client.get(f"/api/v1/evidence/{ev_id}/file").content == raw_bytes
    app.state.engine.dispose()


@pytest.mark.parametrize("tamper_mode", ["missing", "corrupted"])
def test_missing_or_corrupted_private_file_does_not_reach_analyzer(
    pg_test_url: str, seeded_pg, tmp_path, tamper_mode: str
) -> None:
    calls: list[AnalysisRequest] = []

    class _SpyAnalyzer:
        def analyze(self, request: AnalysisRequest) -> ProposedFinding:
            calls.append(request)
            return ProposedFinding(
                finding_id="fnd_spy",
                audit_id=request.audit_id,
                rule_id=request.rule_id,
                evidence_id=request.evidence_id,
                processing_status=ProcessingStatus.COMPLETED,
                proposed_outcome=ProposedOutcome.PASS,
                observation="Should not run.",
            )

    settings = make_test_settings(
        database_url=pg_test_url,
        storage_dir=tmp_path / f"tamper_{tamper_mode}",
        environment="test",
        analysis_auto_dispatch=False,
    )
    app = create_app(settings, analyzer=_SpyAnalyzer())
    app.dependency_overrides[get_current_user_id] = lambda: CANONICAL_DEALER_USER_ID
    client = TestClient(app)

    up = client.post(
        f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/{CANONICAL_RULE_ID}/evidence",
        files={"file": ("counter.jpg", make_image_bytes("JPEG"), "image/jpeg")},
    )
    assert up.status_code == 201
    ev_id = up.json()["evidence_id"]

    storage_dir = settings.resolve_evidence_storage_dir()
    stored_file = next(storage_dir.iterdir())
    if tamper_mode == "missing":
        stored_file.unlink()
    else:
        stored_file.write_bytes(b"corrupted-bytes-mismatch-sha256")

    assert app.state.analysis_dispatcher.process_one(ev_id) is True
    assert calls == []

    # Batch 2 RBAC restricts raw advisory AI findings to AUDITOR/ADMIN.
    assert (
        client.get(
            f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/{CANONICAL_RULE_ID}/finding"
        ).status_code
        == 403
    )
    app.dependency_overrides[get_current_user_id] = lambda: CANONICAL_AUDITOR_USER_ID
    finding_resp = client.get(
        f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/{CANONICAL_RULE_ID}/finding"
    )
    assert finding_resp.status_code == 200
    body = finding_resp.json()
    assert body["processing_status"] == "failed"
    assert body["proposed_outcome"] is None
    assert str(storage_dir) not in body["observation"]
    app.state.engine.dispose()


def test_claim_execution_handles_unexpected_db_error_during_terminal_commit(
    pg_test_url: str, seeded_pg, tmp_path
) -> None:
    settings = make_test_settings(
        database_url=pg_test_url,
        storage_dir=tmp_path / "term_err",
        environment="test",
        analysis_auto_dispatch=False,
    )
    app = create_app(settings)
    app.dependency_overrides[get_current_user_id] = lambda: CANONICAL_DEALER_USER_ID
    client = TestClient(app)

    up = client.post(
        f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/{CANONICAL_RULE_ID}/evidence",
        files={"file": ("counter.jpg", make_image_bytes("JPEG"), "image/jpeg")},
    )
    ev_id = up.json()["evidence_id"]

    job = claim_next_analysis_job(
        app.state.session_factory,
        lease_seconds=30,
        preferred_evidence_id=ev_id,
    )
    assert job is not None
    outcome = execute_claimed_job(
        job,
        storage=EvidenceStorage(settings.resolve_evidence_storage_dir()),
        analyzer_factory=lambda: GeminiVisionAnalyzer(settings=settings),
    )
    assert outcome.processing_status == ProcessingStatus.PROVIDER_UNAVAILABLE

    # Verify DB error leaves evidence intact for recovery rather than deleting it.
    engine = build_engine(settings)
    try:
        with session_scope(build_session_factory(engine)) as session:
            finding = session.execute(
                select(AnalysisFinding).where(AnalysisFinding.evidence_id == ev_id)
            ).scalar_one()
            assert finding.processing_status == "processing"
    finally:
        engine.dispose()
        app.state.engine.dispose()
