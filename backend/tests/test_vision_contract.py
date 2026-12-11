"""Tests for the isolated Batch 1 vision contract and JSON examples."""

import json
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from auditra.vision.contracts import (
    AnalysisRequest,
    ProcessingStatus,
    ProposedFinding,
    ProposedOutcome,
    VisionAnalyzer,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
EXAMPLES_DIR = REPO_ROOT / "contracts" / "batch-1" / "examples"


def test_vision_contract_imports_without_framework_db_or_sdk() -> None:
    code = (
        "import sys; "
        "import auditra.vision.contracts as c; "
        "forbidden = {'fastapi', 'sqlalchemy', 'psycopg', 'google.genai'}; "
        "loaded = forbidden.intersection(sys.modules); "
        "assert not loaded, f'Unexpected imports: {loaded}'; "
        "assert hasattr(c, 'ProposedFinding')"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_proposed_finding_fixture_matches_python_contract_and_ids() -> None:
    assigned = json.loads((EXAMPLES_DIR / "assigned-audit.json").read_text(encoding="utf-8"))
    uploaded = json.loads((EXAMPLES_DIR / "uploaded-evidence.json").read_text(encoding="utf-8"))
    finding_raw = json.loads((EXAMPLES_DIR / "proposed-finding.json").read_text(encoding="utf-8"))

    finding = ProposedFinding.model_validate(finding_raw)

    assert finding.advisory_only is True
    assert finding.processing_status == ProcessingStatus.COMPLETED
    assert finding.proposed_outcome == ProposedOutcome.INSUFFICIENT_EVIDENCE
    assert finding.audit_id == assigned["audit_id"] == uploaded["audit_id"]
    assert finding.rule_id == assigned["rules"][0]["rule_id"] == uploaded["rule_id"]
    assert finding.evidence_id == uploaded["evidence_id"]


def test_pending_and_unavailable_states_cannot_carry_an_outcome() -> None:
    with pytest.raises(ValidationError):
        ProposedFinding(
            finding_id="fnd_1",
            audit_id="aud_1",
            rule_id="rule_counter_unobstructed",
            evidence_id="ev_1",
            processing_status=ProcessingStatus.PENDING,
            proposed_outcome=ProposedOutcome.PASS,
            observation="Pending jobs must not include an outcome.",
        )

    pending = ProposedFinding(
        finding_id="fnd_1",
        audit_id="aud_1",
        rule_id="rule_counter_unobstructed",
        evidence_id="ev_1",
        processing_status=ProcessingStatus.PROVIDER_UNAVAILABLE,
        proposed_outcome=None,
        observation="Vision provider is temporarily unreachable.",
    )
    assert pending.proposed_outcome is None


def test_completed_status_requires_proposed_outcome() -> None:
    with pytest.raises(ValidationError):
        ProposedFinding(
            finding_id="fnd_2",
            audit_id="aud_1",
            rule_id="rule_counter_unobstructed",
            evidence_id="ev_2",
            processing_status=ProcessingStatus.COMPLETED,
            proposed_outcome=None,
            observation="Completed jobs require an outcome.",
        )


def test_analysis_request_and_protocol_contract() -> None:
    class StubAnalyzer:
        def analyze(self, request: AnalysisRequest) -> ProposedFinding:
            return ProposedFinding(
                finding_id="fnd_stub",
                audit_id=request.audit_id,
                rule_id=request.rule_id,
                evidence_id=request.evidence_id,
                processing_status=ProcessingStatus.COMPLETED,
                proposed_outcome=ProposedOutcome.NEEDS_REVIEW,
                observation="Stub check completed for contract verification.",
            )

    analyzer: VisionAnalyzer = StubAnalyzer()
    req = AnalysisRequest(
        audit_id="aud_2026_12_voltra_s17",
        rule_id="rule_counter_unobstructed",
        rule_criterion="Counter and approach must be clear.",
        required_view="Full counter and customer approach.",
        evidence_id="ev_20261211_s17_counter_01",
        image_bytes=b"\xff\xd8\xff\xe0stub-jpeg",
        media_type="image/jpeg",
    )
    finding = analyzer.analyze(req)
    assert finding.proposed_outcome == ProposedOutcome.NEEDS_REVIEW
