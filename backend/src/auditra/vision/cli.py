"""Standalone local CLI runner for single-image Batch 1 vision analysis."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys
from typing import Sequence

from auditra.vision.contracts import AllowedMediaType, AnalysisRequest, VisionAnalyzer
from auditra.vision.gemini import GeminiVisionAnalyzer

DEFAULT_AUDIT_ID = "aud_2026_12_voltra_s17"
DEFAULT_RULE_ID = "rule_counter_unobstructed"
DEFAULT_CRITERION = (
    "The entire checkout and service counter surface and its direct customer "
    "approach path must remain clear of boxes, promotional standees, loose "
    "cables, and temporary clutter."
)
DEFAULT_REQUIRED_VIEW = (
    "Full checkout counter and unobstructed customer approach captured in one frame."
)

_EXTENSION_MEDIA_TYPES: dict[str, AllowedMediaType] = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}


def detect_media_type(
    image_path: Path, explicit_media_type: AllowedMediaType | None = None
) -> AllowedMediaType:
    """Resolve an allowed media type from CLI flag or image file extension."""
    if explicit_media_type is not None:
        return explicit_media_type
    media_type = _EXTENSION_MEDIA_TYPES.get(image_path.suffix.lower())
    if media_type is None:
        supported = ", ".join(sorted(_EXTENSION_MEDIA_TYPES))
        raise ValueError(
            f"Unsupported image extension '{image_path.suffix}'. Supported: {supported}"
        )
    return media_type


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI argument parser."""
    parser = argparse.ArgumentParser(
        description="Run synchronous Gemini counter-photo analysis on a local image."
    )
    parser.add_argument("image_path", type=Path, help="Path to JPEG, PNG, or WebP image.")
    parser.add_argument("--audit-id", default=DEFAULT_AUDIT_ID)
    parser.add_argument("--rule-id", default=DEFAULT_RULE_ID)
    parser.add_argument("--criterion", default=DEFAULT_CRITERION)
    parser.add_argument("--required-view", default=DEFAULT_REQUIRED_VIEW)
    parser.add_argument("--evidence-id", default=None)
    parser.add_argument(
        "--media-type",
        choices=("image/jpeg", "image/png", "image/webp"),
        default=None,
    )
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    analyzer: VisionAnalyzer | None = None,
) -> int:
    """Execute single-image analysis and print a validated ProposedFinding JSON payload."""
    parser = build_parser()
    args = parser.parse_args(argv)
    image_path: Path = args.image_path

    if not image_path.is_file():
        print(f"Error: image file not found: {image_path}", file=sys.stderr)
        return 1

    image_bytes = image_path.read_bytes()
    if not image_bytes:
        print(f"Error: image file is empty: {image_path}", file=sys.stderr)
        return 1

    try:
        media_type = detect_media_type(image_path, args.media_type)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    evidence_id = args.evidence_id or f"ev_local_{image_path.stem}"
    request = AnalysisRequest(
        audit_id=args.audit_id,
        rule_id=args.rule_id,
        rule_criterion=args.criterion,
        required_view=args.required_view,
        evidence_id=evidence_id,
        image_bytes=image_bytes,
        media_type=media_type,
    )

    active_analyzer = analyzer or GeminiVisionAnalyzer()
    finding = active_analyzer.analyze(request)
    print(finding.model_dump_json(indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
