"""Unit tests for deterministic Pillow-based local image quality checks."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter
import pytest

from auditra.vision.contracts import QualityWarningCode
from auditra.vision.quality import (
    GUIDANCE_BLURRY,
    GUIDANCE_LOW_RESOLUTION,
    GUIDANCE_TOO_DARK,
    UnreadableImageError,
    assess_image_quality,
)
from tests.pg_helpers import make_animated_webp_bytes

COUNTER_PHOTOS_DIR = (
    Path(__file__).resolve().parents[1] / "evaluation" / "counter_photos"
)


def _make_sharp_patterned_image(
    size: tuple[int, int] = (800, 600),
    *,
    fmt: str = "JPEG",
    low_val: int = 80,
    high_val: int = 190,
) -> bytes:
    """Create a deterministic high-contrast checkerboard image."""
    img = Image.new("RGB", size, (low_val, low_val, low_val))
    draw = ImageDraw.Draw(img)
    step = 16
    for y in range(0, size[1], step):
        for x in range(0, size[0], step):
            if ((x // step) + (y // step)) % 2 == 0:
                draw.rectangle(
                    [x, y, min(x + step - 1, size[0] - 1), min(y + step - 1, size[1] - 1)],
                    fill=(high_val, high_val, high_val),
                )
    buf = BytesIO()
    img.save(buf, format=fmt)
    return buf.getvalue()


def _encode_image(img: Image.Image, *, fmt: str = "JPEG", exif: bytes | None = None) -> bytes:
    buf = BytesIO()
    if exif is not None:
        img.save(buf, format=fmt, exif=exif)
    else:
        img.save(buf, format=fmt)
    return buf.getvalue()


@pytest.mark.parametrize(
    ("fmt", "media_type"),
    [
        ("JPEG", "image/jpeg"),
        ("PNG", "image/png"),
        ("WEBP", "image/webp"),
    ],
)
def test_clean_sharp_images_emit_no_warnings_and_preserve_bytes(
    fmt: str, media_type: str
) -> None:
    raw = _make_sharp_patterned_image(size=(800, 600), fmt=fmt)
    snapshot = bytes(raw)

    warnings = assess_image_quality(raw, media_type)  # type: ignore[arg-type]

    assert warnings == []
    assert raw == snapshot


def test_real_evaluation_counter_photos_pass_quality_checks() -> None:
    for filename in (
        "clear_counter.jpg",
        "obstructed_counter.jpg",
        "cropped_approach.jpg",
        "corrected_counter.jpg",
    ):
        photo_bytes = (COUNTER_PHOTOS_DIR / filename).read_bytes()
        assert assess_image_quality(photo_bytes, "image/jpeg") == []


def test_blurry_image_emits_blurry_warning() -> None:
    sharp_bytes = _make_sharp_patterned_image(size=(800, 600), fmt="PNG")
    with Image.open(BytesIO(sharp_bytes)) as img:
        blurred = img.filter(ImageFilter.GaussianBlur(radius=6))
        blurred_bytes = _encode_image(blurred, fmt="PNG")

    warnings = assess_image_quality(blurred_bytes, "image/png")

    assert len(warnings) == 1
    assert warnings[0].code == QualityWarningCode.BLURRY
    assert warnings[0].severity == "warning"
    assert warnings[0].guidance == GUIDANCE_BLURRY


def test_dark_image_emits_too_dark_warning() -> None:
    dark_img = Image.new("RGB", (800, 600), (18, 18, 18))
    dark_bytes = _encode_image(dark_img, fmt="JPEG")

    warnings = assess_image_quality(dark_bytes, "image/jpeg")

    assert [w.code for w in warnings] == [QualityWarningCode.TOO_DARK]
    assert warnings[0].severity == "warning"
    assert warnings[0].guidance == GUIDANCE_TOO_DARK


def test_overexposed_image_emits_too_bright_warning() -> None:
    bright_img = Image.new("RGB", (800, 600), (250, 250, 250))
    bright_bytes = _encode_image(bright_img, fmt="JPEG")

    warnings = assess_image_quality(bright_bytes, "image/jpeg")

    assert [w.code for w in warnings] == [QualityWarningCode.TOO_BRIGHT]
    assert warnings[0].severity == "warning"
    assert "glare" in warnings[0].guidance.lower() or "lighting" in warnings[0].guidance.lower()


@pytest.mark.parametrize(
    "size",
    [
        (320, 240),
        (640, 360),
        (400, 700),
    ],
)
def test_low_resolution_image_emits_low_resolution_warning(size: tuple[int, int]) -> None:
    small_bytes = _make_sharp_patterned_image(size=size, fmt="PNG")

    warnings = assess_image_quality(small_bytes, "image/png")

    assert any(w.code == QualityWarningCode.LOW_RESOLUTION for w in warnings)
    low_res = next(w for w in warnings if w.code == QualityWarningCode.LOW_RESOLUTION)
    assert low_res.guidance == GUIDANCE_LOW_RESOLUTION


def test_portrait_high_enough_resolution_passes_checks() -> None:
    portrait_bytes = _make_sharp_patterned_image(size=(480, 640), fmt="PNG")

    assert assess_image_quality(portrait_bytes, "image/png") == []


def test_exif_orientation_is_normalized_for_dimensions_and_quality() -> None:
    # Stored as 640x480 with EXIF Orientation=6 (90 deg CW -> transposed to 480x640).
    raw = _make_sharp_patterned_image(size=(640, 480), fmt="JPEG")
    with Image.open(BytesIO(raw)) as img:
        exif = img.getexif()
        exif[0x0112] = 6  # Orientation: Rotate 90 CW
        rotated_bytes = _encode_image(img, fmt="JPEG", exif=exif.tobytes())

    assert assess_image_quality(rotated_bytes, "image/jpeg") == []

    # Stored as 700x400 with EXIF Orientation=6 -> transposed 400x700 (short side < 480).
    small_raw = _make_sharp_patterned_image(size=(700, 400), fmt="JPEG")
    with Image.open(BytesIO(small_raw)) as small_img:
        exif = small_img.getexif()
        exif[0x0112] = 6
        small_rotated_bytes = _encode_image(small_img, fmt="JPEG", exif=exif.tobytes())

    warnings = assess_image_quality(small_rotated_bytes, "image/jpeg")
    assert [w.code for w in warnings] == [QualityWarningCode.LOW_RESOLUTION]


def test_multiple_quality_issues_emit_all_matching_warnings() -> None:
    small_dark = _encode_image(Image.new("RGB", (320, 240), (15, 15, 15)), fmt="PNG")

    warnings = assess_image_quality(small_dark, "image/png")

    assert {w.code for w in warnings} == {
        QualityWarningCode.LOW_RESOLUTION,
        QualityWarningCode.TOO_DARK,
    }


def test_invalid_or_corrupt_images_raise_unreadable_image_error() -> None:
    with pytest.raises(UnreadableImageError):
        assess_image_quality(b"", "image/jpeg")

    with pytest.raises(UnreadableImageError):
        assess_image_quality(b"plain text not an image", "image/jpeg")

    valid_jpeg = _make_sharp_patterned_image(size=(640, 480), fmt="JPEG")
    with pytest.raises(UnreadableImageError):
        assess_image_quality(valid_jpeg[: len(valid_jpeg) // 2], "image/jpeg")

    # Format spoofing: PNG bytes declared as image/jpeg.
    png_bytes = _make_sharp_patterned_image(size=(640, 480), fmt="PNG")
    with pytest.raises(UnreadableImageError):
        assess_image_quality(png_bytes, "image/jpeg")

    # Unsupported media type string.
    with pytest.raises(UnreadableImageError):
        assess_image_quality(png_bytes, "image/gif")  # type: ignore[arg-type]

    # Animated WebP rejected.
    animated = make_animated_webp_bytes()
    with pytest.raises(UnreadableImageError):
        assess_image_quality(animated, "image/webp")

    # Pixel cap exceeded.
    with pytest.raises(UnreadableImageError):
        assess_image_quality(png_bytes, "image/png", max_image_pixels=100_000)
