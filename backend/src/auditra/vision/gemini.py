"""Gemini-backed implementation of Batch 1 VisionAnalyzer and Batch 2 multi-rule analysis."""

from __future__ import annotations

import base64
from collections.abc import Sequence
from datetime import datetime, timezone
import json
import logging
import re
import time
from typing import Any, Literal, Protocol
from uuid import uuid4

from google import genai
from google.genai import _interactions_errors as interactions_errors
from google.genai import errors as genai_errors
from google.genai._gaos import errors as gaos_errors
import httpx
import httpx2
from pydantic import BaseModel, Field, ValidationError

from auditra.config import Settings, get_settings
from auditra.vision.contracts import (
    AnalysisJobInput,
    AnalysisJobResult,
    AnalysisRequest,
    BoundingRegion,
    JobPurpose,
    ProcessingStatus,
    ProposedFinding,
    ProposedFindingV2,
    ProposedOutcome,
    QualityWarning,
    TokenUsage,
    VerificationMode,
)
from auditra.vision.prompts import (
    UnsupportedPromptVersionError,
    build_multirule_prompt,
)
from auditra.vision.rules import validate_job_rule_inputs

logger = logging.getLogger(__name__)

MAX_OBSERVATION_LENGTH = 500

_SYSTEM_INSTRUCTION = """You are an advisory visual compliance inspector for retail dealership audits.
Evaluate the provided photograph strictly against the supplied rule_criterion and required_view.
Never fabricate a pass or fail when required areas are obscured, cropped, or unreadable.

Return JSON matching the requested schema with:
- proposed_outcome:
  - "pass": The counter surface and customer approach path are clearly visible and unobstructed.
  - "fail": A visible obstruction (boxes, promotional standees, loose cables, clutter, or barriers) blocks the counter or customer approach path.
  - "insufficient_evidence": The image is readable as a photo, but required visual proof is missing, cropped out (for example, cropped above floor level hiding the customer approach), or too dark/blurry to verify the rule.
  - "needs_review": The required view is framed, but the scene is genuinely ambiguous and requires human auditor inspection.
- observation: One concise, factual sentence (1 to 500 characters) explaining what is visible in the frame and why it supports the proposed_outcome.
"""


class _GeminiVisionPayload(BaseModel):
    """Structured JSON payload expected from Gemini for Batch 1 single-image calls."""

    proposed_outcome: ProposedOutcome
    observation: str = Field(min_length=1, max_length=MAX_OBSERVATION_LENGTH)


class _GeminiBoundingRegionPayload(BaseModel):
    """Schema passed to Gemini for optional bounding regions (validated per item)."""

    evidence_id: str
    label: str
    x_min: float
    y_min: float
    x_max: float
    y_max: float
    object_present: bool | None = None
    visibility: Literal[
        "visible", "absent", "ambiguous", "insufficient_evidence"
    ] | None = None


class _GeminiMultiRulePayload(BaseModel):
    """Structured JSON payload expected from Gemini for Batch 2 multi-rule calls."""

    proposed_outcome: ProposedOutcome
    observation: str = Field(min_length=1, max_length=MAX_OBSERVATION_LENGTH)
    evidence_ids: list[str] = Field(default_factory=list)
    bounding_regions: list[_GeminiBoundingRegionPayload] = Field(default_factory=list)
    target_visibility: Literal[
        "visible_compliant",
        "visible_violation",
        "absent",
        "ambiguous",
        "insufficient_evidence",
    ] | None = None


class InteractionsResourceProtocol(Protocol):
    """Minimal subset of `client.interactions` required by GeminiVisionAnalyzer."""

    def create(self, **kwargs: Any) -> Any:
        """Create a model interaction synchronously."""
        ...


class GenAIClientProtocol(Protocol):
    """Minimal protocol satisfied by `google.genai.Client` and test doubles."""

    interactions: InteractionsResourceProtocol


_NON_VISIBLE_VISIBILITY_STATES = frozenset(
    {
        "absent",
        "missing",
        "not_visible",
        "not_present",
        "cropped_out",
        "ambiguous",
        "insufficient_evidence",
    }
)

_SUPPRESSED_TARGET_VISIBILITY_STATES = frozenset(
    {"absent", "missing", "ambiguous", "insufficient_evidence"}
)

_ABSENCE_LABEL_RE = re.compile(
    r"(?:^|\b)(?:missing|absent|not visible|not present|no signage|no promo(?:tional)?|"
    r"no material|no collateral|empty (?:wall|zone|shelf|counter|area|display|space)|"
    r"blank wall|cropped(?: out)?|out of frame|off camera|unverified|"
    r"insufficient(?: evidence)?|ambiguous (?:target|object|signage|view|item))(?:\b|$)"
)

_CLAUSE_SPLIT_RE = re.compile(
    r"[.;,\n]+|\b(?:while|whereas|but|however|although|yet)\b|\s+and\s+",
    re.IGNORECASE,
)

_ABSENCE_CLAUSE_RE = re.compile(
    r"\b(?:absent|missing|not\s+present|not\s+visible|not\s+displayed|not\s+shown|"
    r"not\s+installed|not\s+found|unseen|unavailable|cropped\s+out|out\s+of\s+frame|"
    r"off\s+camera|omitted|lacking|nowhere\s+to\s+be\s+seen|cannot\s+be\s+seen)\b|"
    r"\b(?:no|zero|without(?:\s+any)?)\s+[a-z0-9\s_-]{1,40}\s+"
    r"(?:is|are|was|were|appears?|visible|present|installed|displayed|found|shown|seen|on\s+the|in\s+the)\b|"
    r"\b(?:is|are)\s+(?:completely\s+|totally\s+|entirely\s+)?(?:empty|blank|bare)\b|"
    r"\b(?:empty|blank|bare)\s+(?:wall|shelf|shelves|counter|zone|display|space|area)\b",
    re.IGNORECASE,
)

_AMBIGUOUS_CLAUSE_RE = re.compile(
    r"\b(?:ambiguous|unclear|indistinct|inconclusive|cannot\s+confirm|cannot\s+determine|"
    r"cannot\s+(?:be\s+)?verif(?:y|ied)|hard\s+to\s+tell|requires\s+human)\b",
    re.IGNORECASE,
)

_VISIBLE_DEFECT_CLAUSE_RE = re.compile(
    r"\b(?:block(?:s|ed|ing)?|obstruct(?:s|ed|ing)?|stack(?:s|ed|ing)?|pile(?:d|s)?|"
    r"torn|ripped|damaged|broken|cracked|fallen|toppled|tipped|leaning|tangled|messy|"
    r"disheveled|crowded|clutter(?:ed)?|spill(?:ed|s)?|stain(?:s|ed)?|debris|trash|"
    r"litter|dust(?:y)?|dirty|mismatched|misaligned|differs|does\s+not\s+match|"
    r"incorrect|outdated|wrong|crooked|peeling|faded|lying|resting|standing|"
    r"visibly\s+(?:installed|present))\b",
    re.IGNORECASE,
)

_STOPWORD_TOKENS = frozenset(
    {
        "the",
        "a",
        "an",
        "of",
        "on",
        "in",
        "for",
        "with",
        "to",
        "from",
        "by",
        "at",
        "is",
        "are",
        "was",
        "were",
        "visible",
        "required",
        "object",
        "item",
        "target",
        "zone",
        "area",
    }
)


def _stem_token(token: str) -> str:
    if token.endswith("ies") and len(token) > 4:
        return token[:-3] + "y"
    if token.endswith("es") and len(token) > 4 and not token.endswith("ses"):
        return token[:-2]
    if token.endswith("s") and len(token) > 3 and not token.endswith("ss"):
        return token[:-1]
    return token


def _content_tokens(text: str) -> set[str]:
    normalized = re.sub(r"[^a-z0-9]+", " ", text.lower())
    return {
        _stem_token(tok)
        for tok in normalized.split()
        if len(tok) > 2 and tok not in _STOPWORD_TOKENS
    }


def _is_non_visible_region_label(label: str) -> bool:
    normalized = re.sub(r"[-_]+", " ", label.lower()).strip()
    return bool(_ABSENCE_LABEL_RE.search(normalized))


def _is_region_suppressed_by_observation(
    *,
    label: str,
    observation: str,
    proposed_outcome: ProposedOutcome,
) -> bool:
    clauses = [c.strip() for c in _CLAUSE_SPLIT_RE.split(observation) if c.strip()]
    absence_clauses = [c for c in clauses if _ABSENCE_CLAUSE_RE.search(c)]
    visible_defect_clauses = [
        c
        for c in clauses
        if not _ABSENCE_CLAUSE_RE.search(c) and _VISIBLE_DEFECT_CLAUSE_RE.search(c)
    ]

    label_tokens = _content_tokens(label)
    if absence_clauses:
        for clause in absence_clauses:
            clause_tokens = _content_tokens(clause)
            if label_tokens & clause_tokens:
                # Only suppress if a visible-defect clause does not affirm this label as visible.
                affirmed_visible = any(
                    label_tokens & _content_tokens(vclause)
                    for vclause in visible_defect_clauses
                )
                if not affirmed_visible:
                    return True
        if not visible_defect_clauses and proposed_outcome != ProposedOutcome.PASS:
            return True

    if proposed_outcome == ProposedOutcome.NEEDS_REVIEW:
        ambiguous_clauses = [
            c
            for c in clauses
            if _AMBIGUOUS_CLAUSE_RE.search(c) and not _VISIBLE_DEFECT_CLAUSE_RE.search(c)
        ]
        if ambiguous_clauses:
            for clause in ambiguous_clauses:
                if label_tokens & _content_tokens(clause):
                    return True

    return False


def filter_valid_bounding_regions(
    raw_regions: Sequence[Any],
    *,
    proposed_outcome: ProposedOutcome,
    observation: str,
    target_visibility: str | None = None,
    job_id: str | None = None,
    rule_id: str | None = None,
) -> list[BoundingRegion]:
    """Validate region geometry and suppress fabricated absent/unverified regions."""
    normalized_target_vis = (
        target_visibility.strip().lower()
        if isinstance(target_visibility, str) and target_visibility.strip()
        else None
    )
    valid_regions: list[BoundingRegion] = []

    for region_item in raw_regions:
        raw_object_present = (
            region_item.get("object_present")
            if isinstance(region_item, dict)
            else getattr(region_item, "object_present", None)
        )
        raw_visibility = (
            region_item.get("visibility")
            if isinstance(region_item, dict)
            else getattr(region_item, "visibility", None)
        )
        normalized_visibility = (
            raw_visibility.strip().lower()
            if isinstance(raw_visibility, str) and raw_visibility.strip()
            else None
        )

        try:
            region = BoundingRegion.model_validate(region_item, from_attributes=True)
        except ValidationError:
            logger.warning(
                "Dropped invalid bounding region geometry for job_id=%s rule_id=%s",
                job_id,
                rule_id,
            )
            continue

        suppress_reason: str | None = None
        if raw_object_present is False:
            suppress_reason = "object_present=false"
        elif normalized_visibility in _NON_VISIBLE_VISIBILITY_STATES:
            suppress_reason = f"visibility={normalized_visibility}"
        elif _is_non_visible_region_label(region.label):
            suppress_reason = "absent_or_unverified_label"
        elif proposed_outcome == ProposedOutcome.INSUFFICIENT_EVIDENCE:
            suppress_reason = "insufficient_evidence_outcome"
        elif normalized_target_vis in _SUPPRESSED_TARGET_VISIBILITY_STATES and not (
            raw_object_present is True and normalized_visibility == "visible"
        ):
            suppress_reason = f"target_visibility={normalized_target_vis}"
        elif not (
            raw_object_present is True
            and normalized_visibility == "visible"
            and normalized_target_vis in {"visible_violation", "visible_compliant"}
        ) and _is_region_suppressed_by_observation(
            label=region.label,
            observation=observation,
            proposed_outcome=proposed_outcome,
        ):
            suppress_reason = "absent_or_ambiguous_observation"

        if suppress_reason is not None:
            logger.warning(
                "Suppressed non-visible bounding region (%s) for job_id=%s rule_id=%s",
                suppress_reason,
                job_id,
                rule_id,
            )
            continue

        valid_regions.append(region)

    return valid_regions


def _read_usage_field(raw_usage: Any, keys: tuple[str, ...]) -> Any:
    if isinstance(raw_usage, dict):
        for key in keys:
            if key in raw_usage and raw_usage[key] is not None:
                return raw_usage[key]
        return None
    for key in keys:
        val = getattr(raw_usage, key, None)
        if val is not None:
            return val
    return None


def _coerce_optional_token_int(value: Any) -> tuple[int | None, bool]:
    if value is None:
        return None, True
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None, False
    return value, True


def _coerce_optional_cost_float(value: Any) -> tuple[float | None, bool]:
    if value is None:
        return None, True
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None, False
    numeric = float(value)
    if numeric < 0.0 or numeric != numeric or numeric in (float("inf"), float("-inf")):
        return None, False
    return numeric, True


def extract_interaction_token_usage(
    interaction: Any,
    *,
    job_id: str | None = None,
    rule_id: str | None = None,
) -> TokenUsage | None:
    """Safely extract optional token telemetry from a Gemini SDK interaction response.

    Supports Interactions API `interaction.usage` (`total_input_tokens`,
    `total_output_tokens`, `total_tokens`) as well as generateContent-style
    `usage_metadata` / dictionary shapes without inventing zero counts.
    """
    raw_usage = getattr(interaction, "usage", None)
    if raw_usage is None:
        raw_usage = getattr(interaction, "usage_metadata", None)
    if raw_usage is None:
        return None

    if isinstance(raw_usage, (str, bytes, list, tuple, set, int, float, bool)):
        logger.warning(
            "Ignored unexpected SDK usage metadata type for job_id=%s rule_id=%s",
            job_id,
            rule_id,
        )
        return None

    raw_in = _read_usage_field(
        raw_usage,
        ("total_input_tokens", "input_token_count", "input_tokens", "prompt_token_count"),
    )
    raw_out = _read_usage_field(
        raw_usage,
        (
            "total_output_tokens",
            "output_token_count",
            "output_tokens",
            "candidates_token_count",
            "response_token_count",
        ),
    )
    raw_tot = _read_usage_field(raw_usage, ("total_tokens", "total_token_count"))
    raw_cost = _read_usage_field(raw_usage, ("cost_usd", "estimated_cost_usd"))

    in_tok, in_ok = _coerce_optional_token_int(raw_in)
    out_tok, out_ok = _coerce_optional_token_int(raw_out)
    tot_tok, tot_ok = _coerce_optional_token_int(raw_tot)
    cost_usd, cost_ok = _coerce_optional_cost_float(raw_cost)

    if not (in_ok and out_ok and tot_ok and cost_ok):
        logger.warning(
            "Ignored invalid SDK usage metadata field(s) for job_id=%s rule_id=%s",
            job_id,
            rule_id,
        )

    if in_tok is None and out_tok is None and tot_tok is None and cost_usd is None:
        return None

    try:
        return TokenUsage(
            input_token_count=in_tok,
            output_token_count=out_tok,
            total_token_count=tot_tok,
            cost_usd=cost_usd,
        )
    except ValidationError:
        logger.warning(
            "Ignored inconsistent SDK token usage totals for job_id=%s rule_id=%s",
            job_id,
            rule_id,
        )
        return None


def _new_finding_id() -> str:
    return f"fnd_{uuid4().hex[:16]}"


def _normalize_observation(text: str, fallback: str) -> str:
    cleaned = " ".join(text.split())
    if not cleaned:
        cleaned = fallback
    if len(cleaned) <= MAX_OBSERVATION_LENGTH:
        return cleaned
    return f"{cleaned[: MAX_OBSERVATION_LENGTH - 3].rstrip()}..."


def _strip_markdown_fences(raw_text: str) -> str:
    stripped = raw_text.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        return "\n".join(lines).strip()
    return stripped


def _build_user_prompt(request: AnalysisRequest) -> str:
    return (
        f"Audit rule ID: {request.rule_id}\n"
        f"Rule criterion: {request.rule_criterion}\n"
        f"Required view: {request.required_view}\n"
        "Inspect the attached photograph and return a JSON object with "
        "`proposed_outcome` and a concise `observation` (1-500 characters)."
    )


def _extract_status_code(exc: Exception) -> int | None:
    status_code = getattr(exc, "status_code", None)
    if isinstance(status_code, int):
        return status_code
    code = getattr(exc, "code", None)
    if isinstance(code, int):
        return code
    return None


def _is_quota_exhausted_message(message: str) -> bool:
    lowered = message.lower()
    return any(
        token in lowered
        for token in (
            "quota",
            "billing",
            "insufficient_quota",
            "resource_exhausted",
            "resource exhausted",
        )
    )


def _is_unsupported_model_error(status_code: int | None, message: str) -> bool:
    if status_code == 404:
        return True
    if status_code == 400:
        lowered = message.lower()
        return "model" in lowered and any(
            token in lowered
            for token in ("not found", "unsupported", "not supported", "unknown")
        )
    return False


class GeminiVisionAnalyzer:
    """Synchronous Gemini adapter conforming to `auditra.vision.contracts.VisionAnalyzer`."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        api_key: str | None = None,
        model: str | None = None,
        timeout_seconds: int | None = None,
        client: GenAIClientProtocol | None = None,
    ) -> None:
        resolved_settings = settings or get_settings()
        raw_key = api_key if api_key is not None else resolved_settings.gemini_api_key
        self._api_key = raw_key.strip() if isinstance(raw_key, str) and raw_key.strip() else None
        resolved_model = model if model is not None else resolved_settings.gemini_model
        self._model = resolved_model.strip() or "gemini-4-hydrogen"
        self._timeout_seconds = (
            timeout_seconds
            if timeout_seconds is not None
            else resolved_settings.gemini_timeout_seconds
        )
        self._client = client

    def _get_client(self) -> GenAIClientProtocol | None:
        if self._client is not None:
            return self._client
        if not self._api_key:
            return None
        self._client = genai.Client(
            api_key=self._api_key,
            http_options={
                "timeout": int(self._timeout_seconds * 1000),
                "retry_options": {"attempts": 1},
            },
        )
        return self._client

    def _build_finding(
        self,
        request: AnalysisRequest,
        *,
        processing_status: ProcessingStatus,
        proposed_outcome: ProposedOutcome | None,
        observation: str,
        fallback_observation: str,
    ) -> ProposedFinding:
        return ProposedFinding(
            finding_id=_new_finding_id(),
            audit_id=request.audit_id,
            rule_id=request.rule_id,
            evidence_id=request.evidence_id,
            processing_status=processing_status,
            proposed_outcome=proposed_outcome,
            observation=_normalize_observation(observation, fallback_observation),
            advisory_only=True,
        )

    def _classify_exception_details(
        self, exc: Exception
    ) -> tuple[ProcessingStatus, str, bool, str, str]:
        """Classify provider/SDK exceptions into (status, error_code, retryable, observation, fallback)."""
        if isinstance(exc, genai_errors.ContinuationInterruptedError):
            if isinstance(exc.__cause__, Exception):
                return self._classify_exception_details(exc.__cause__)
            return (
                ProcessingStatus.PROVIDER_UNAVAILABLE,
                "service_unavailable",
                True,
                "Vision provider stream was interrupted before completion; please retry.",
                "Vision provider stream interrupted.",
            )

        if isinstance(
            exc,
            (
                TimeoutError,
                httpx.TimeoutException,
                httpx2.TimeoutException,
                interactions_errors.APITimeoutError,
            ),
        ):
            return (
                ProcessingStatus.PROVIDER_UNAVAILABLE,
                "timeout",
                True,
                "Vision provider request timed out before returning an analysis.",
                "Vision provider request timed out.",
            )

        if isinstance(
            exc,
            (
                ConnectionError,
                OSError,
                httpx.RequestError,
                httpx2.RequestError,
                gaos_errors.NoResponseError,
                interactions_errors.APIConnectionError,
            ),
        ):
            return (
                ProcessingStatus.PROVIDER_UNAVAILABLE,
                "network_error",
                True,
                "Vision provider could not be reached due to a network error.",
                "Vision provider network error.",
            )

        if isinstance(
            exc,
            (
                gaos_errors.ResponseValidationError,
                interactions_errors.APIResponseValidationError,
            ),
        ):
            return (
                ProcessingStatus.FAILED,
                "malformed_json",
                False,
                "Vision provider returned an unexpected response structure.",
                "Malformed vision provider response.",
            )

        if isinstance(
            exc,
            (
                genai_errors.APIError,
                gaos_errors.GenAiError,
                interactions_errors.APIError,
                interactions_errors.GeminiNextGenAPIClientError,
            ),
        ):
            status_code = _extract_status_code(exc)
            message = f"{getattr(exc, 'message', '')} {exc}"
            if status_code == 429:
                if _is_quota_exhausted_message(message):
                    return (
                        ProcessingStatus.PROVIDER_UNAVAILABLE,
                        "quota_exhausted",
                        False,
                        "Vision provider quota was exhausted; check API quota or billing.",
                        "Vision provider quota exhausted.",
                    )
                return (
                    ProcessingStatus.PROVIDER_UNAVAILABLE,
                    "rate_limited",
                    True,
                    "Vision provider rate limit was exceeded; please retry shortly.",
                    "Vision provider rate limited.",
                )
            if status_code in {401, 403}:
                return (
                    ProcessingStatus.PROVIDER_UNAVAILABLE,
                    "auth_error",
                    False,
                    "Vision provider credentials were rejected; check API key configuration.",
                    "Vision provider authentication failed.",
                )
            if _is_unsupported_model_error(status_code, message):
                return (
                    ProcessingStatus.PROVIDER_UNAVAILABLE,
                    "unsupported_model",
                    False,
                    "Configured vision model is unsupported or unavailable.",
                    "Unsupported vision model.",
                )
            if status_code == 408:
                return (
                    ProcessingStatus.PROVIDER_UNAVAILABLE,
                    "timeout",
                    True,
                    "Vision provider request timed out before returning an analysis.",
                    "Vision provider request timed out.",
                )
            if status_code is None or status_code >= 500:
                return (
                    ProcessingStatus.PROVIDER_UNAVAILABLE,
                    "service_unavailable",
                    True,
                    "Vision provider is temporarily unavailable; please retry analysis.",
                    "Vision provider unavailable.",
                )
            return (
                ProcessingStatus.FAILED,
                "invalid_image",
                False,
                f"Vision provider rejected the analysis request (HTTP {status_code}).",
                "Vision analysis request failed.",
            )

        return (
            ProcessingStatus.FAILED,
            "internal_error",
            False,
            "Vision analysis failed due to an unexpected processing error.",
            "Vision analysis failed.",
        )

    def _classify_exception(
        self, request: AnalysisRequest, exc: Exception
    ) -> ProposedFinding:
        processing_status, _error_code, _retryable, observation, fallback = (
            self._classify_exception_details(exc)
        )
        return self._build_finding(
            request,
            processing_status=processing_status,
            proposed_outcome=None,
            observation=observation,
            fallback_observation=fallback,
        )

    def _parse_interaction_response(
        self, request: AnalysisRequest, interaction: Any
    ) -> ProposedFinding:
        interaction_status = getattr(interaction, "status", None)
        if interaction_status in {"failed", "cancelled"}:
            return self._build_finding(
                request,
                processing_status=ProcessingStatus.PROVIDER_UNAVAILABLE,
                proposed_outcome=None,
                observation=f"Vision provider interaction ended with status '{interaction_status}'.",
                fallback_observation="Vision provider interaction failed.",
            )

        raw_text = getattr(interaction, "output_text", None)
        if not isinstance(raw_text, str) or not raw_text.strip():
            return self._build_finding(
                request,
                processing_status=ProcessingStatus.FAILED,
                proposed_outcome=None,
                observation="Vision provider returned an empty response.",
                fallback_observation="Vision provider returned an empty response.",
            )

        cleaned_json = _strip_markdown_fences(raw_text)
        try:
            decoded = json.loads(cleaned_json)
        except json.JSONDecodeError:
            return self._build_finding(
                request,
                processing_status=ProcessingStatus.FAILED,
                proposed_outcome=None,
                observation="Vision provider returned malformed JSON output.",
                fallback_observation="Malformed JSON output.",
            )

        if not isinstance(decoded, dict):
            return self._build_finding(
                request,
                processing_status=ProcessingStatus.FAILED,
                proposed_outcome=None,
                observation="Vision provider returned a non-object JSON payload.",
                fallback_observation="Malformed JSON payload.",
            )

        raw_observation = decoded.get("observation")
        if not isinstance(raw_observation, str) or not raw_observation.strip():
            return self._build_finding(
                request,
                processing_status=ProcessingStatus.FAILED,
                proposed_outcome=None,
                observation="Vision provider omitted a valid observation message.",
                fallback_observation="Missing observation message.",
            )

        normalized_payload = {
            "proposed_outcome": decoded.get("proposed_outcome"),
            "observation": _normalize_observation(
                raw_observation,
                "Vision analysis completed.",
            ),
        }

        try:
            validated = _GeminiVisionPayload.model_validate(normalized_payload)
        except ValidationError:
            return self._build_finding(
                request,
                processing_status=ProcessingStatus.FAILED,
                proposed_outcome=None,
                observation="Vision provider returned an invalid outcome or payload.",
                fallback_observation="Invalid provider payload.",
            )

        return self._build_finding(
            request,
            processing_status=ProcessingStatus.COMPLETED,
            proposed_outcome=validated.proposed_outcome,
            observation=validated.observation,
            fallback_observation="Vision analysis completed.",
        )

    def analyze(self, request: AnalysisRequest) -> ProposedFinding:
        """Analyze an evidence image synchronously using the configured Gemini model."""
        client = self._get_client()
        if client is None:
            return self._build_finding(
                request,
                processing_status=ProcessingStatus.PROVIDER_UNAVAILABLE,
                proposed_outcome=None,
                observation=(
                    "Gemini API credentials are not configured; set "
                    "AUDITRA_GEMINI_API_KEY to run vision analysis."
                ),
                fallback_observation="Gemini API credentials are not configured.",
            )

        encoded_image = base64.b64encode(request.image_bytes).decode("ascii")
        try:
            interaction = client.interactions.create(
                model=self._model,
                system_instruction=_SYSTEM_INSTRUCTION,
                input=[
                    {"type": "text", "text": _build_user_prompt(request)},
                    {
                        "type": "image",
                        "data": encoded_image,
                        "mime_type": request.media_type,
                    },
                ],
                store=False,
                timeout=float(self._timeout_seconds),
                response_format={
                    "type": "text",
                    "mime_type": "application/json",
                    "schema": _GeminiVisionPayload.model_json_schema(),
                },
            )
        except Exception as exc:
            return self._classify_exception(request, exc)

        return self._parse_interaction_response(request, interaction)

    def _build_v2_result(
        self,
        job: AnalysisJobInput,
        *,
        processing_status: ProcessingStatus,
        proposed_outcome: ProposedOutcome | None,
        observation: str,
        fallback_observation: str,
        evidence_ids: list[str] | None = None,
        bounding_regions: list[BoundingRegion] | None = None,
        quality_warnings: Sequence[QualityWarning] = (),
        model_name: str | None = None,
        error_code: str | None = None,
        retryable: bool = False,
        started_at: float | None = None,
        token_usage: TokenUsage | None = None,
    ) -> AnalysisJobResult:
        latency_ms = (
            max(0, int((time.monotonic() - started_at) * 1000))
            if started_at is not None
            else None
        )
        finding = ProposedFindingV2(
            finding_id=_new_finding_id(),
            job_id=job.job_id,
            audit_id=job.audit_id,
            rule_id=job.rule_id,
            submission_id=job.submission_id,
            submission_version=job.submission_version,
            job_purpose=job.job_purpose,
            proof_id=job.proof_id,
            evidence_ids=(
                evidence_ids
                if evidence_ids is not None
                else [item.evidence_id for item in job.evidence_items]
            ),
            processing_status=processing_status,
            proposed_outcome=proposed_outcome,
            observation=_normalize_observation(observation, fallback_observation),
            bounding_regions=bounding_regions if bounding_regions is not None else [],
            quality_warnings=list(quality_warnings),
            advisory_only=True,
            model_name=model_name,
            prompt_version=job.prompt_version,
            completed_at=datetime.now(timezone.utc),
        )
        return AnalysisJobResult(
            finding=finding,
            error_code=error_code,
            retryable=retryable,
            latency_ms=latency_ms,
            token_usage=token_usage,
        )

    def _parse_multirule_response(
        self,
        job: AnalysisJobInput,
        interaction: Any,
        *,
        effective_model: str,
        quality_warnings: Sequence[QualityWarning],
        started_at: float,
    ) -> AnalysisJobResult:
        token_usage = extract_interaction_token_usage(
            interaction,
            job_id=job.job_id,
            rule_id=job.rule_id,
        )
        interaction_status = getattr(interaction, "status", None)
        if interaction_status in {"failed", "cancelled"}:
            return self._build_v2_result(
                job,
                processing_status=ProcessingStatus.PROVIDER_UNAVAILABLE,
                proposed_outcome=None,
                observation=f"Vision provider interaction ended with status '{interaction_status}'.",
                fallback_observation="Vision provider interaction failed.",
                quality_warnings=quality_warnings,
                model_name=effective_model,
                error_code="service_unavailable",
                retryable=True,
                started_at=started_at,
                token_usage=token_usage,
            )

        raw_text = getattr(interaction, "output_text", None)
        if not isinstance(raw_text, str) or not raw_text.strip():
            return self._build_v2_result(
                job,
                processing_status=ProcessingStatus.FAILED,
                proposed_outcome=None,
                observation="Vision provider returned an empty response.",
                fallback_observation="Vision provider returned an empty response.",
                quality_warnings=quality_warnings,
                model_name=effective_model,
                error_code="empty_output",
                retryable=False,
                started_at=started_at,
                token_usage=token_usage,
            )

        cleaned_json = _strip_markdown_fences(raw_text)
        try:
            decoded = json.loads(cleaned_json)
        except json.JSONDecodeError:
            return self._build_v2_result(
                job,
                processing_status=ProcessingStatus.FAILED,
                proposed_outcome=None,
                observation="Vision provider returned malformed JSON output.",
                fallback_observation="Malformed JSON output.",
                quality_warnings=quality_warnings,
                model_name=effective_model,
                error_code="malformed_json",
                retryable=False,
                started_at=started_at,
                token_usage=token_usage,
            )

        if not isinstance(decoded, dict):
            return self._build_v2_result(
                job,
                processing_status=ProcessingStatus.FAILED,
                proposed_outcome=None,
                observation="Vision provider returned a non-object JSON payload.",
                fallback_observation="Malformed JSON payload.",
                quality_warnings=quality_warnings,
                model_name=effective_model,
                error_code="malformed_json",
                retryable=False,
                started_at=started_at,
                token_usage=token_usage,
            )

        authorized_ids = {item.evidence_id for item in job.evidence_items}
        raw_evidence_ids = decoded.get("evidence_ids")
        if raw_evidence_ids is not None:
            if not isinstance(raw_evidence_ids, list) or not all(
                isinstance(item, str) and item.strip() for item in raw_evidence_ids
            ):
                return self._build_v2_result(
                    job,
                    processing_status=ProcessingStatus.FAILED,
                    proposed_outcome=None,
                    observation="Vision provider returned malformed evidence_ids list.",
                    fallback_observation="Invalid evidence_ids list.",
                    quality_warnings=quality_warnings,
                    model_name=effective_model,
                    error_code="schema_validation_failed",
                    retryable=False,
                    started_at=started_at,
                    token_usage=token_usage,
                )
            for ev_id in raw_evidence_ids:
                if ev_id not in authorized_ids:
                    return self._build_v2_result(
                        job,
                        processing_status=ProcessingStatus.FAILED,
                        proposed_outcome=None,
                        observation="Vision provider referenced an unauthorized evidence_id.",
                        fallback_observation="Unauthorized evidence reference.",
                        quality_warnings=quality_warnings,
                        model_name=effective_model,
                        error_code="invalid_evidence_ref",
                        retryable=False,
                        started_at=started_at,
                        token_usage=token_usage,
                    )

        raw_regions = decoded.get("bounding_regions")
        if raw_regions is not None and not isinstance(raw_regions, list):
            return self._build_v2_result(
                job,
                processing_status=ProcessingStatus.FAILED,
                proposed_outcome=None,
                observation="Vision provider returned a non-list bounding_regions field.",
                fallback_observation="Invalid bounding_regions payload.",
                quality_warnings=quality_warnings,
                model_name=effective_model,
                error_code="schema_validation_failed",
                retryable=False,
                started_at=started_at,
                token_usage=token_usage,
            )

        for region_item in raw_regions or []:
            if isinstance(region_item, dict):
                region_ev_id = region_item.get("evidence_id")
                if isinstance(region_ev_id, str) and region_ev_id not in authorized_ids:
                    return self._build_v2_result(
                        job,
                        processing_status=ProcessingStatus.FAILED,
                        proposed_outcome=None,
                        observation="Vision provider bounding region referenced an unauthorized evidence_id.",
                        fallback_observation="Unauthorized bounding region reference.",
                        quality_warnings=quality_warnings,
                        model_name=effective_model,
                        error_code="invalid_evidence_ref",
                        retryable=False,
                        started_at=started_at,
                        token_usage=token_usage,
                    )

        raw_observation = decoded.get("observation")
        if not isinstance(raw_observation, str) or not raw_observation.strip():
            return self._build_v2_result(
                job,
                processing_status=ProcessingStatus.FAILED,
                proposed_outcome=None,
                observation="Vision provider omitted a valid observation message.",
                fallback_observation="Missing observation message.",
                quality_warnings=quality_warnings,
                model_name=effective_model,
                error_code="schema_validation_failed",
                retryable=False,
                started_at=started_at,
                token_usage=token_usage,
            )

        try:
            validated_outcome = ProposedOutcome(decoded.get("proposed_outcome"))
        except ValueError:
            return self._build_v2_result(
                job,
                processing_status=ProcessingStatus.FAILED,
                proposed_outcome=None,
                observation="Vision provider returned an invalid proposed_outcome value.",
                fallback_observation="Invalid proposed_outcome value.",
                quality_warnings=quality_warnings,
                model_name=effective_model,
                error_code="schema_validation_failed",
                retryable=False,
                started_at=started_at,
                token_usage=token_usage,
            )

        if raw_evidence_ids:
            deduped_ids = list(dict.fromkeys(raw_evidence_ids))
        else:
            deduped_ids = [item.evidence_id for item in job.evidence_items]

        raw_target_visibility = decoded.get("target_visibility")
        validated_target_visibility: str | None = None
        if raw_target_visibility is not None and isinstance(raw_target_visibility, str):
            validated_target_visibility = raw_target_visibility

        valid_regions = filter_valid_bounding_regions(
            raw_regions or [],
            proposed_outcome=validated_outcome,
            observation=raw_observation,
            target_visibility=validated_target_visibility,
            job_id=job.job_id,
            rule_id=job.rule_id,
        )
        for region in valid_regions:
            if region.evidence_id not in deduped_ids:
                deduped_ids.append(region.evidence_id)

        return self._build_v2_result(
            job,
            processing_status=ProcessingStatus.COMPLETED,
            proposed_outcome=validated_outcome,
            observation=raw_observation,
            fallback_observation="Vision analysis completed.",
            evidence_ids=deduped_ids,
            bounding_regions=valid_regions,
            quality_warnings=quality_warnings,
            model_name=effective_model,
            error_code=None,
            retryable=False,
            started_at=started_at,
            token_usage=token_usage,
        )

    def analyze_multirule(
        self,
        job: AnalysisJobInput,
        *,
        quality_warnings: Sequence[QualityWarning] = (),
    ) -> AnalysisJobResult:
        """Analyze a dynamic multi-rule job synchronously with zero internal retries."""
        started_at = time.monotonic()
        effective_model = (
            job.model_name.strip()
            if isinstance(job.model_name, str) and job.model_name.strip()
            else self._model
        )

        if job.verification_mode == VerificationMode.MANUAL_ONLY:
            return self._build_v2_result(
                job,
                processing_status=ProcessingStatus.COMPLETED,
                proposed_outcome=ProposedOutcome.NEEDS_REVIEW,
                observation="Rule requires manual auditor verification; visual AI skipped.",
                fallback_observation="Rule requires manual auditor verification; visual AI skipped.",
                evidence_ids=[item.evidence_id for item in job.evidence_items],
                bounding_regions=[],
                quality_warnings=quality_warnings,
                model_name=None,
                error_code=None,
                retryable=False,
                started_at=started_at,
                token_usage=None,
            )

        rule_error = validate_job_rule_inputs(job)
        if rule_error == "missing_reference_image":
            return self._build_v2_result(
                job,
                processing_status=ProcessingStatus.FAILED,
                proposed_outcome=None,
                observation=(
                    "Rule requires an approved reference image for comparison, "
                    "but none was provided in the job input."
                ),
                fallback_observation="Missing required reference image.",
                quality_warnings=quality_warnings,
                model_name=effective_model,
                error_code="missing_reference_image",
                retryable=False,
                started_at=started_at,
            )

        if not job.evidence_items:
            if job.job_purpose == JobPurpose.CORRECTION_COMPARISON:
                observation = (
                    "No corrective proof photographs were provided for AFTER comparison. "
                    "Submit a new corrective proof photograph; an approved reference image "
                    "cannot substitute for corrective proof."
                    if job.reference_image is not None
                    else (
                        "No corrective proof photographs were provided for AFTER comparison. "
                        "Retake and submit a current corrective proof photograph matching the required view."
                    )
                )
                return self._build_v2_result(
                    job,
                    processing_status=ProcessingStatus.COMPLETED,
                    proposed_outcome=ProposedOutcome.INSUFFICIENT_EVIDENCE,
                    observation=observation,
                    fallback_observation="Missing corrective proof photograph.",
                    evidence_ids=[],
                    bounding_regions=[],
                    quality_warnings=quality_warnings,
                    model_name=None,
                    error_code=None,
                    retryable=False,
                    started_at=started_at,
                    token_usage=None,
                )
            return self._build_v2_result(
                job,
                processing_status=ProcessingStatus.COMPLETED,
                proposed_outcome=ProposedOutcome.INSUFFICIENT_EVIDENCE,
                observation=(
                    "No authorized evidence photographs were provided for this rule, "
                    "so compliance cannot be verified."
                ),
                fallback_observation="No evidence photographs provided.",
                evidence_ids=[],
                bounding_regions=[],
                quality_warnings=quality_warnings,
                model_name=effective_model,
                error_code=None,
                retryable=False,
                started_at=started_at,
            )

        try:
            built = build_multirule_prompt(job, quality_warnings=quality_warnings)
        except UnsupportedPromptVersionError as exc:
            return self._build_v2_result(
                job,
                processing_status=ProcessingStatus.FAILED,
                proposed_outcome=None,
                observation=str(exc),
                fallback_observation="Unsupported prompt version.",
                quality_warnings=quality_warnings,
                model_name=effective_model,
                error_code="unsupported_prompt_version",
                retryable=False,
                started_at=started_at,
            )

        client = self._get_client()
        if client is None:
            return self._build_v2_result(
                job,
                processing_status=ProcessingStatus.PROVIDER_UNAVAILABLE,
                proposed_outcome=None,
                observation=(
                    "Gemini API credentials are not configured; set "
                    "AUDITRA_GEMINI_API_KEY to run vision analysis."
                ),
                fallback_observation="Gemini API credentials are not configured.",
                quality_warnings=quality_warnings,
                model_name=effective_model,
                error_code="missing_credentials",
                retryable=False,
                started_at=started_at,
            )

        try:
            interaction = client.interactions.create(
                model=effective_model,
                system_instruction=built.system_instruction,
                input=built.input_parts,
                store=False,
                timeout=float(self._timeout_seconds),
                automatic_continuation=False,
                response_format={
                    "type": "text",
                    "mime_type": "application/json",
                    "schema": _GeminiMultiRulePayload.model_json_schema(),
                },
            )
        except Exception as exc:
            processing_status, error_code, retryable, observation, fallback = (
                self._classify_exception_details(exc)
            )
            return self._build_v2_result(
                job,
                processing_status=processing_status,
                proposed_outcome=None,
                observation=observation,
                fallback_observation=fallback,
                quality_warnings=quality_warnings,
                model_name=effective_model,
                error_code=error_code,
                retryable=retryable,
                started_at=started_at,
            )

        return self._parse_multirule_response(
            job,
            interaction,
            effective_model=effective_model,
            quality_warnings=quality_warnings,
            started_at=started_at,
        )
