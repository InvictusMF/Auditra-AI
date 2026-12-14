"""Offline unit tests for the Gemini vision adapter and local CLI runner."""

from __future__ import annotations

import base64
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from google.genai import errors as genai_errors
from google.genai import _interactions_errors as interactions_errors
from google.genai._gaos import errors as gaos_errors
from google.genai._gaos.types.interactions.error import Error as GaosErrorDetail
import httpx
import httpx2
import pytest

from auditra.config import Settings
from auditra.vision.cli import main as cli_main
from auditra.vision.contracts import (
    AnalysisRequest,
    ProcessingStatus,
    ProposedFinding,
    ProposedOutcome,
    VisionAnalyzer,
)
from auditra.vision.gemini import GeminiVisionAnalyzer, MAX_OBSERVATION_LENGTH


def _make_settings(**overrides: Any) -> Settings:
    defaults: dict[str, Any] = {
        "environment": "test",
        "gemini_api_key": "test-dummy-key-never-used",
        "gemini_model": "gemini-4-hydrogen",
        "gemini_timeout_seconds": 15,
    }
    defaults.update(overrides)
    return Settings(**defaults)


def _make_request(**overrides: Any) -> AnalysisRequest:
    defaults: dict[str, Any] = {
        "audit_id": "aud_2026_12_voltra_s17",
        "rule_id": "rule_counter_unobstructed",
        "rule_criterion": (
            "Counter surface and direct customer approach path must remain clear."
        ),
        "required_view": "Full checkout counter and customer approach in one frame.",
        "evidence_id": "ev_20261211_s17_counter_01",
        "image_bytes": b"\xff\xd8\xff\xe0mock-jpeg-bytes",
        "media_type": "image/jpeg",
    }
    defaults.update(overrides)
    return AnalysisRequest(**defaults)


class _FakeInteractions:
    def __init__(self, handler: Any) -> None:
        self._handler = handler
        self.calls: list[dict[str, Any]] = []

    def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        return self._handler(kwargs)


class _FakeClient:
    def __init__(self, handler: Any) -> None:
        self.interactions = _FakeInteractions(handler)


def _make_httpx_response(status_code: int, payload: dict[str, Any]) -> httpx.Response:
    return httpx.Response(
        status_code=status_code,
        json=payload,
        request=httpx.Request("POST", "https://generativelanguage.googleapis.com/v1/interactions"),
    )


def test_gemini_adapter_satisfies_vision_analyzer_protocol() -> None:
    analyzer: VisionAnalyzer = GeminiVisionAnalyzer(
        settings=_make_settings(),
        client=_FakeClient(
            lambda _kw: SimpleNamespace(
                status="completed",
                output_text=json.dumps(
                    {
                        "proposed_outcome": "pass",
                        "observation": "Counter and approach are clear.",
                    }
                ),
            )
        ),
    )
    assert isinstance(analyzer, GeminiVisionAnalyzer)


@pytest.mark.parametrize(
    ("outcome", "observation"),
    [
        (ProposedOutcome.PASS, "Counter surface and customer approach are clear."),
        (ProposedOutcome.FAIL, "Stacked cardboard boxes block the customer approach."),
        (
            ProposedOutcome.INSUFFICIENT_EVIDENCE,
            "Photo is cropped above floor level and hides the customer approach.",
        ),
        (
            ProposedOutcome.NEEDS_REVIEW,
            "Glare across the lower aisle obscures whether a cable crosses the path.",
        ),
    ],
)
def test_analyze_supports_all_four_proposed_outcomes(
    outcome: ProposedOutcome, observation: str
) -> None:
    fake_client = _FakeClient(
        lambda _kw: SimpleNamespace(
            status="completed",
            output_text=json.dumps(
                {
                    "proposed_outcome": outcome.value,
                    "observation": observation,
                }
            ),
        )
    )
    analyzer = GeminiVisionAnalyzer(settings=_make_settings(), client=fake_client)
    request = _make_request()

    finding = analyzer.analyze(request)

    assert isinstance(finding, ProposedFinding)
    assert finding.processing_status == ProcessingStatus.COMPLETED
    assert finding.proposed_outcome == outcome
    assert finding.observation == observation
    assert finding.audit_id == request.audit_id
    assert finding.rule_id == request.rule_id
    assert finding.evidence_id == request.evidence_id
    assert finding.advisory_only is True
    assert finding.finding_id.startswith("fnd_")


def test_analyze_sends_criterion_required_view_and_encoded_image() -> None:
    fake_client = _FakeClient(
        lambda _kw: SimpleNamespace(
            status="completed",
            output_text=json.dumps(
                {
                    "proposed_outcome": "pass",
                    "observation": "Full counter and approach visible and clear.",
                }
            ),
        )
    )
    analyzer = GeminiVisionAnalyzer(settings=_make_settings(), client=fake_client)
    request = _make_request(
        media_type="image/png",
        image_bytes=b"\x89PNG\r\n\x1a\nfake-png",
    )

    analyzer.analyze(request)

    assert len(fake_client.interactions.calls) == 1
    call = fake_client.interactions.calls[0]
    assert call["model"] == "gemini-4-hydrogen"
    assert call["store"] is False
    assert request.rule_criterion in call["input"][0]["text"]
    assert request.required_view in call["input"][0]["text"]
    assert call["input"][1] == {
        "type": "image",
        "data": base64.b64encode(request.image_bytes).decode("ascii"),
        "mime_type": "image/png",
    }
    assert call["response_format"]["type"] == "text"
    assert call["response_format"]["mime_type"] == "application/json"
    assert call["timeout"] == 15.0


def test_analyze_generates_unique_finding_ids_and_preserves_identifiers() -> None:
    fake_client = _FakeClient(
        lambda _kw: SimpleNamespace(
            status="completed",
            output_text=json.dumps(
                {
                    "proposed_outcome": "pass",
                    "observation": "Clear counter.",
                }
            ),
        )
    )
    analyzer = GeminiVisionAnalyzer(settings=_make_settings(), client=fake_client)
    req_one = _make_request(
        audit_id="aud_custom_1",
        rule_id="rule_custom_1",
        evidence_id="ev_custom_1",
    )
    req_two = _make_request(
        audit_id="aud_custom_2",
        rule_id="rule_custom_2",
        evidence_id="ev_custom_2",
    )

    first = analyzer.analyze(req_one)
    second = analyzer.analyze(req_two)

    assert first.finding_id != second.finding_id
    assert first.audit_id == "aud_custom_1"
    assert first.rule_id == "rule_custom_1"
    assert first.evidence_id == "ev_custom_1"
    assert second.audit_id == "aud_custom_2"
    assert second.rule_id == "rule_custom_2"
    assert second.evidence_id == "ev_custom_2"


def test_analyze_truncates_observations_exceeding_500_chars() -> None:
    long_observation = "A" * 650
    fake_client = _FakeClient(
        lambda _kw: SimpleNamespace(
            status="completed",
            output_text=json.dumps(
                {
                    "proposed_outcome": "needs_review",
                    "observation": long_observation,
                }
            ),
        )
    )
    analyzer = GeminiVisionAnalyzer(settings=_make_settings(), client=fake_client)

    finding = analyzer.analyze(_make_request())

    assert finding.processing_status == ProcessingStatus.COMPLETED
    assert finding.proposed_outcome == ProposedOutcome.NEEDS_REVIEW
    assert 1 <= len(finding.observation) <= MAX_OBSERVATION_LENGTH
    assert finding.observation.endswith("...")


def test_analyze_handles_markdown_fenced_json_response() -> None:
    fenced = (
        "```json\n"
        '{"proposed_outcome": "fail", "observation": "Display stand blocks aisle."}\n'
        "```"
    )
    fake_client = _FakeClient(
        lambda _kw: SimpleNamespace(status="completed", output_text=fenced)
    )
    analyzer = GeminiVisionAnalyzer(settings=_make_settings(), client=fake_client)

    finding = analyzer.analyze(_make_request())

    assert finding.processing_status == ProcessingStatus.COMPLETED
    assert finding.proposed_outcome == ProposedOutcome.FAIL
    assert finding.observation == "Display stand blocks aisle."


@pytest.mark.parametrize("api_key", [None, "", "   "])
def test_missing_api_key_returns_provider_unavailable(api_key: str | None) -> None:
    analyzer = GeminiVisionAnalyzer(settings=_make_settings(gemini_api_key=api_key))
    request = _make_request()

    finding = analyzer.analyze(request)

    assert finding.processing_status == ProcessingStatus.PROVIDER_UNAVAILABLE
    assert finding.proposed_outcome is None
    assert finding.advisory_only is True
    assert finding.audit_id == request.audit_id
    assert finding.rule_id == request.rule_id
    assert finding.evidence_id == request.evidence_id
    assert 1 <= len(finding.observation) <= MAX_OBSERVATION_LENGTH


@pytest.mark.parametrize(
    "exc",
    [
        TimeoutError("timed out"),
        httpx2.ReadTimeout("read timed out"),
        httpx.ReadTimeout("read timed out"),
    ],
)
def test_provider_timeout_returns_provider_unavailable(exc: Exception) -> None:
    def _raise(_kw: dict[str, Any]) -> Any:
        raise exc

    analyzer = GeminiVisionAnalyzer(
        settings=_make_settings(),
        client=_FakeClient(_raise),
    )

    finding = analyzer.analyze(_make_request())

    assert finding.processing_status == ProcessingStatus.PROVIDER_UNAVAILABLE
    assert finding.proposed_outcome is None
    assert "timed out" in finding.observation.lower()


@pytest.mark.parametrize(
    "exc",
    [
        ConnectionError("connection reset"),
        httpx2.ConnectError("dns lookup failed"),
        gaos_errors.NoResponseError("no response received"),
    ],
)
def test_network_error_returns_provider_unavailable(exc: Exception) -> None:
    def _raise(_kw: dict[str, Any]) -> Any:
        raise exc

    analyzer = GeminiVisionAnalyzer(
        settings=_make_settings(),
        client=_FakeClient(_raise),
    )

    finding = analyzer.analyze(_make_request())

    assert finding.processing_status == ProcessingStatus.PROVIDER_UNAVAILABLE
    assert finding.proposed_outcome is None
    assert finding.advisory_only is True


def test_quota_exhaustion_429_returns_provider_unavailable() -> None:
    raw_res = _make_httpx_response(
        429, {"error": {"code": 429, "message": "Resource exhausted", "status": "RESOURCE_EXHAUSTED"}}
    )
    err_data = gaos_errors.CreateInteractionClientErrorData(
        error=GaosErrorDetail(code="429", message="Quota exceeded")
    )

    def _raise(_kw: dict[str, Any]) -> Any:
        raise gaos_errors.CreateInteractionClientError(err_data, raw_res)

    analyzer = GeminiVisionAnalyzer(
        settings=_make_settings(),
        client=_FakeClient(_raise),
    )

    finding = analyzer.analyze(_make_request())

    assert finding.processing_status == ProcessingStatus.PROVIDER_UNAVAILABLE
    assert finding.proposed_outcome is None
    assert "quota" in finding.observation.lower()


def test_legacy_api_error_429_returns_provider_unavailable() -> None:
    def _raise(_kw: dict[str, Any]) -> Any:
        raise genai_errors.APIError(
            429,
            {"error": {"message": "Rate limit exceeded"}},
            response=None,
        )

    analyzer = GeminiVisionAnalyzer(
        settings=_make_settings(),
        client=_FakeClient(_raise),
    )

    finding = analyzer.analyze(_make_request())

    assert finding.processing_status == ProcessingStatus.PROVIDER_UNAVAILABLE
    assert finding.proposed_outcome is None


def test_server_error_503_returns_provider_unavailable() -> None:
    raw_res = _make_httpx_response(
        503, {"error": {"code": 503, "message": "Service unavailable"}}
    )
    err_data = gaos_errors.CreateInteractionServerErrorData(
        error=GaosErrorDetail(code="503", message="Service unavailable")
    )

    def _raise(_kw: dict[str, Any]) -> Any:
        raise gaos_errors.CreateInteractionServerError(err_data, raw_res)

    analyzer = GeminiVisionAnalyzer(
        settings=_make_settings(),
        client=_FakeClient(_raise),
    )

    finding = analyzer.analyze(_make_request())

    assert finding.processing_status == ProcessingStatus.PROVIDER_UNAVAILABLE
    assert finding.proposed_outcome is None


def test_bad_request_400_returns_failed() -> None:
    raw_res = _make_httpx_response(
        400, {"error": {"code": 400, "message": "Invalid image bytes"}}
    )
    err_data = gaos_errors.CreateInteractionClientErrorData(
        error=GaosErrorDetail(code="400", message="Invalid image bytes")
    )

    def _raise(_kw: dict[str, Any]) -> Any:
        raise gaos_errors.CreateInteractionClientError(err_data, raw_res)

    analyzer = GeminiVisionAnalyzer(
        settings=_make_settings(),
        client=_FakeClient(_raise),
    )

    finding = analyzer.analyze(_make_request())

    assert finding.processing_status == ProcessingStatus.FAILED
    assert finding.proposed_outcome is None


def test_interactions_timeout_and_connection_errors_return_provider_unavailable() -> None:
    req = httpx.Request("POST", "https://generativelanguage.googleapis.com/v1/interactions")
    for exc in (
        interactions_errors.APITimeoutError(request=req),
        interactions_errors.APIConnectionError(message="network reset", request=req),
    ):
        analyzer = GeminiVisionAnalyzer(
            settings=_make_settings(),
            client=_FakeClient(lambda _kw, err=exc: (_ for _ in ()).throw(err)),
        )
        finding = analyzer.analyze(_make_request())
        assert finding.processing_status == ProcessingStatus.PROVIDER_UNAVAILABLE
        assert finding.proposed_outcome is None


@pytest.mark.parametrize(
    ("status_code", "exc_cls", "expected_status"),
    [
        (429, interactions_errors.RateLimitError, ProcessingStatus.PROVIDER_UNAVAILABLE),
        (401, interactions_errors.AuthenticationError, ProcessingStatus.PROVIDER_UNAVAILABLE),
        (403, interactions_errors.PermissionDeniedError, ProcessingStatus.PROVIDER_UNAVAILABLE),
        (503, interactions_errors.InternalServerError, ProcessingStatus.PROVIDER_UNAVAILABLE),
        (400, interactions_errors.BadRequestError, ProcessingStatus.FAILED),
    ],
)
def test_interactions_status_errors_map_correctly(
    status_code: int,
    exc_cls: type[interactions_errors.APIStatusError],
    expected_status: ProcessingStatus,
) -> None:
    raw_res = _make_httpx_response(
        status_code,
        {"error": {"code": status_code, "message": f"HTTP {status_code}"}},
    )
    exc = exc_cls(f"Error code: {status_code}", response=raw_res, body=None)

    analyzer = GeminiVisionAnalyzer(
        settings=_make_settings(),
        client=_FakeClient(lambda _kw: (_ for _ in ()).throw(exc)),
    )
    request = _make_request()
    finding = analyzer.analyze(request)

    assert finding.processing_status == expected_status
    assert finding.proposed_outcome is None


def test_interactions_response_validation_error_returns_failed() -> None:
    raw_res = _make_httpx_response(200, {"unexpected": "shape"})
    exc = interactions_errors.APIResponseValidationError(
        response=raw_res,
        body={"unexpected": "shape"},
    )
    analyzer = GeminiVisionAnalyzer(
        settings=_make_settings(),
        client=_FakeClient(lambda _kw: (_ for _ in ()).throw(exc)),
    )

    finding = analyzer.analyze(_make_request())
    assert finding.processing_status == ProcessingStatus.FAILED
    assert finding.proposed_outcome is None


def test_continuation_interrupted_error_returns_provider_unavailable() -> None:
    exc = genai_errors.ContinuationInterruptedError(
        "Timed out during continuation",
        interaction_id="ix_1",
        continuation_token="tok_1",
    )
    exc.__cause__ = TimeoutError("deadline exceeded")

    analyzer = GeminiVisionAnalyzer(
        settings=_make_settings(),
        client=_FakeClient(lambda _kw: (_ for _ in ()).throw(exc)),
    )
    request = _make_request()
    finding = analyzer.analyze(request)

    assert finding.processing_status == ProcessingStatus.PROVIDER_UNAVAILABLE
    assert finding.proposed_outcome is None


@pytest.mark.parametrize(
    "raw_output",
    [
        "",
        "   ",
        "not json at all",
        '["unexpected", "array"]',
        '{"proposed_outcome": "approved", "observation": "Unknown label."}',
        '{"proposed_outcome": "pass", "observation": "   "}',
        '{"proposed_outcome": "pass"}',
    ],
)
def test_malformed_model_output_returns_failed(raw_output: str) -> None:
    fake_client = _FakeClient(
        lambda _kw: SimpleNamespace(status="completed", output_text=raw_output)
    )
    analyzer = GeminiVisionAnalyzer(settings=_make_settings(), client=fake_client)
    request = _make_request()

    finding = analyzer.analyze(request)

    assert finding.processing_status == ProcessingStatus.FAILED
    assert finding.proposed_outcome is None


def test_interactions_timeout_and_connection_errors_return_provider_unavailable() -> None:
    req = httpx.Request("POST", "https://generativelanguage.googleapis.com/v1/interactions")
    for exc in (
        interactions_errors.APITimeoutError(request=req),
        interactions_errors.APIConnectionError(message="network reset", request=req),
    ):
        analyzer = GeminiVisionAnalyzer(
            settings=_make_settings(),
            client=_FakeClient(lambda _kw, err=exc: (_ for _ in ()).throw(err)),
        )
        finding = analyzer.analyze(_make_request())
        assert finding.processing_status == ProcessingStatus.PROVIDER_UNAVAILABLE
        assert finding.proposed_outcome is None


@pytest.mark.parametrize(
    ("status_code", "exc_cls", "expected_status"),
    [
        (429, interactions_errors.RateLimitError, ProcessingStatus.PROVIDER_UNAVAILABLE),
        (401, interactions_errors.AuthenticationError, ProcessingStatus.PROVIDER_UNAVAILABLE),
        (403, interactions_errors.PermissionDeniedError, ProcessingStatus.PROVIDER_UNAVAILABLE),
        (503, interactions_errors.InternalServerError, ProcessingStatus.PROVIDER_UNAVAILABLE),
        (400, interactions_errors.BadRequestError, ProcessingStatus.FAILED),
    ],
)
def test_interactions_status_errors_map_correctly(
    status_code: int,
    exc_cls: type[interactions_errors.APIStatusError],
    expected_status: ProcessingStatus,
) -> None:
    raw_res = _make_httpx_response(
        status_code,
        {"error": {"code": status_code, "message": f"HTTP {status_code}"}},
    )
    exc = exc_cls(f"Error code: {status_code}", response=raw_res, body=None)

    analyzer = GeminiVisionAnalyzer(
        settings=_make_settings(),
        client=_FakeClient(lambda _kw: (_ for _ in ()).throw(exc)),
    )
    request = _make_request()
    finding = analyzer.analyze(request)

    assert finding.processing_status == expected_status
    assert finding.proposed_outcome is None


def test_interactions_response_validation_error_returns_failed() -> None:
    raw_res = _make_httpx_response(200, {"unexpected": "shape"})
    exc = interactions_errors.APIResponseValidationError(
        response=raw_res,
        body={"unexpected": "shape"},
    )
    analyzer = GeminiVisionAnalyzer(
        settings=_make_settings(),
        client=_FakeClient(lambda _kw: (_ for _ in ()).throw(exc)),
    )

    finding = analyzer.analyze(_make_request())
    assert finding.processing_status == ProcessingStatus.FAILED
    assert finding.proposed_outcome is None


def test_continuation_interrupted_error_returns_provider_unavailable() -> None:
    exc = genai_errors.ContinuationInterruptedError(
        "Timed out during continuation",
        interaction_id="ix_1",
        continuation_token="tok_1",
    )
    exc.__cause__ = TimeoutError("deadline exceeded")

    analyzer = GeminiVisionAnalyzer(
        settings=_make_settings(),
        client=_FakeClient(lambda _kw: (_ for _ in ()).throw(exc)),
    )
    request = _make_request()
    finding = analyzer.analyze(request)

    assert finding.processing_status == ProcessingStatus.PROVIDER_UNAVAILABLE
    assert finding.proposed_outcome is None
    assert finding.audit_id == request.audit_id
    assert finding.rule_id == request.rule_id
    assert finding.evidence_id == request.evidence_id
    assert finding.advisory_only is True
    assert 1 <= len(finding.observation) <= MAX_OBSERVATION_LENGTH


def test_failed_interaction_status_returns_provider_unavailable() -> None:
    fake_client = _FakeClient(
        lambda _kw: SimpleNamespace(status="failed", output_text=None)
    )
    analyzer = GeminiVisionAnalyzer(settings=_make_settings(), client=fake_client)

    finding = analyzer.analyze(_make_request())

    assert finding.processing_status == ProcessingStatus.PROVIDER_UNAVAILABLE
    assert finding.proposed_outcome is None


def test_cli_runner_outputs_validated_finding_json(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    image_file = tmp_path / "counter_clear.jpg"
    image_file.write_bytes(b"\xff\xd8\xff\xe0local-test-image")

    fake_client = _FakeClient(
        lambda _kw: SimpleNamespace(
            status="completed",
            output_text=json.dumps(
                {
                    "proposed_outcome": "pass",
                    "observation": "Checkout counter and approach are clear.",
                }
            ),
        )
    )
    analyzer = GeminiVisionAnalyzer(settings=_make_settings(), client=fake_client)

    exit_code = cli_main([str(image_file)], analyzer=analyzer)
    captured = capsys.readouterr()

    assert exit_code == 0
    parsed = ProposedFinding.model_validate_json(captured.out)
    assert parsed.processing_status == ProcessingStatus.COMPLETED
    assert parsed.proposed_outcome == ProposedOutcome.PASS
    assert parsed.evidence_id == "ev_local_counter_clear"


def test_cli_runner_rejects_unsupported_extension(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bad_file = tmp_path / "notes.txt"
    bad_file.write_text("not an image", encoding="utf-8")

    exit_code = cli_main([str(bad_file)])
    captured = capsys.readouterr()

    assert exit_code == 1
    assert "Unsupported image extension" in captured.err
