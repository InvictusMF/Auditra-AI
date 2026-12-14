"""Unit tests for strict server-side evidence image validation."""

from __future__ import annotations

from io import BytesIO
import pytest

from auditra.services.image_validation import (
    ImageValidationError,
    read_bounded_bytes,
    validate_image_bytes,
)
from tests.pg_helpers import make_animated_webp_bytes, make_image_bytes


@pytest.mark.parametrize(
    ("fmt", "media_type", "ext"),
    [
        ("JPEG", "image/jpeg", ".jpg"),
        ("PNG", "image/png", ".png"),
        ("WEBP", "image/webp", ".webp"),
    ],
)
def test_accepts_valid_jpeg_png_webp_and_preserves_bytes(
    fmt: str, media_type: str, ext: str
) -> None:
    raw = make_image_bytes(fmt)

    validated = validate_image_bytes(
        raw,
        declared_media_type=media_type,
        max_upload_bytes=10_485_760,
        max_image_pixels=25_000_000,
    )

    assert validated.media_type == media_type
    assert validated.extension == ext
    assert validated.image_bytes == raw
    assert validated.byte_size == len(raw)
    assert validated.width == 32
    assert validated.height == 24
    assert len(validated.sha256_hex) == 64


def test_rejects_empty_file() -> None:
    with pytest.raises(ImageValidationError) as exc:
        validate_image_bytes(
            b"",
            declared_media_type="image/jpeg",
            max_upload_bytes=1024,
            max_image_pixels=100_000,
        )
    assert exc.value.status_code == 400


def test_rejects_text_and_svg_and_executable_masquerading_as_image() -> None:
    for payload in [
        b"plain text disguised as jpg",
        b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
        b"MZ\x90\x00\x03\x00\x00\x00fake-exe",
    ]:
        with pytest.raises(ImageValidationError) as exc:
            validate_image_bytes(
                payload,
                declared_media_type="image/jpeg",
                max_upload_bytes=10_485_760,
                max_image_pixels=25_000_000,
            )
        assert exc.value.status_code == 400


def test_rejects_truncated_jpeg_payload() -> None:
    valid_jpeg = make_image_bytes("JPEG", size=(120, 120))
    truncated = valid_jpeg[: len(valid_jpeg) // 2]

    with pytest.raises(ImageValidationError) as exc:
        validate_image_bytes(
            truncated,
            declared_media_type="image/jpeg",
            max_upload_bytes=10_485_760,
            max_image_pixels=25_000_000,
        )
    assert exc.value.status_code == 400


def test_rejects_unsupported_gif_format() -> None:
    gif_bytes = make_image_bytes("GIF")

    with pytest.raises(ImageValidationError) as exc:
        validate_image_bytes(
            gif_bytes,
            declared_media_type=None,
            max_upload_bytes=10_485_760,
            max_image_pixels=25_000_000,
        )
    assert exc.value.status_code == 415


def test_rejects_mime_spoofing_when_declared_type_mismatches_actual_bytes() -> None:
    png_bytes = make_image_bytes("PNG")

    with pytest.raises(ImageValidationError) as exc:
        validate_image_bytes(
            png_bytes,
            declared_media_type="image/jpeg",
            max_upload_bytes=10_485_760,
            max_image_pixels=25_000_000,
        )
    assert exc.value.status_code == 415


def test_rejects_animated_webp_multiframe_image() -> None:
    animated = make_animated_webp_bytes()

    with pytest.raises(ImageValidationError) as exc:
        validate_image_bytes(
            animated,
            declared_media_type="image/webp",
            max_upload_bytes=10_485_760,
            max_image_pixels=25_000_000,
        )
    assert exc.value.status_code == 415


def test_rejects_oversized_file_bytes_and_bounded_stream_stops_early() -> None:
    png_bytes = make_image_bytes("PNG", size=(64, 64))

    with pytest.raises(ImageValidationError) as exc:
        read_bounded_bytes(BytesIO(png_bytes), max_bytes=len(png_bytes) - 1)
    assert exc.value.status_code == 413


def test_rejects_image_exceeding_pixel_limit() -> None:
    large_png = make_image_bytes("PNG", size=(200, 200))

    with pytest.raises(ImageValidationError) as exc:
        validate_image_bytes(
            large_png,
            declared_media_type="image/png",
            max_upload_bytes=10_485_760,
            max_image_pixels=10_000,
        )
    assert exc.value.status_code == 413
