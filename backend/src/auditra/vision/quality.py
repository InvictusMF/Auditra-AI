"""Deterministic local photographic quality checks using Pillow."""

from __future__ import annotations

from io import BytesIO
import warnings

from PIL import Image, ImageFilter, ImageOps, ImageStat, UnidentifiedImageError

from auditra.vision.contracts import (
    AllowedMediaType,
    QualityWarning,
    QualityWarningCode,
)

DEFAULT_MAX_IMAGE_PIXELS = 25_000_000

# Minimum usable resolution after EXIF orientation normalization (VGA floor):
# below 640x480 (orientation-agnostic), fine retail compliance details such as
# loose cables, small signage text, and product spacing lose legibility.
MIN_LONG_SIDE_PX = 640
MIN_SHORT_SIDE_PX = 480

# Provisional pure-Pillow quality heuristics sanity-checked only against synthetic
# test images. Real-world dealership dataset calibration is still pending; do not
# treat these cutoffs as production-calibrated thresholds.
BLUR_ANALYSIS_MAX_SIDE_PX = 512
BLUR_VARIANCE_THRESHOLD = 300.0

DARK_MEAN_LUMINANCE_THRESHOLD = 55.0
DARK_PIXEL_VALUE_CUTOFF = 35
DARK_PIXEL_RATIO_THRESHOLD = 0.75
DARK_P90_LUMINANCE_THRESHOLD = 85

BRIGHT_MEAN_LUMINANCE_THRESHOLD = 225.0
BRIGHT_PIXEL_VALUE_CUTOFF = 245
BRIGHT_CLIPPED_RATIO_THRESHOLD = 0.35

# Skip blur scoring when illumination is too extreme to preserve edge contrast.
MIN_ILLUMINATION_FOR_BLUR_CHECK = 30.0
MAX_CLIPPED_RATIO_FOR_BLUR_CHECK = 0.70

GUIDANCE_BLURRY = "Hold the camera steady."
GUIDANCE_TOO_DARK = "Retake the photograph with better lighting."
GUIDANCE_TOO_BRIGHT = (
    "Retake the photograph to reduce glare and avoid excessive direct lighting."
)
GUIDANCE_LOW_RESOLUTION = "Move closer to the required display."

_MEDIA_TYPE_TO_FORMAT: dict[str, str] = {
    "image/jpeg": "JPEG",
    "image/png": "PNG",
    "image/webp": "WEBP",
}

_LAPLACIAN_KERNEL = ImageFilter.Kernel(
    size=(3, 3),
    kernel=(-1, -1, -1, -1, 8, -1, -1, -1, -1),
    scale=1,
    offset=128,
)


class UnreadableImageError(ValueError):
    """Raised when image bytes are empty, corrupt, spoofed, or unsafe to decode."""


def _decode_oriented_image(
    image_bytes: bytes,
    media_type: AllowedMediaType,
    *,
    max_image_pixels: int,
) -> Image.Image:
    if not image_bytes:
        raise UnreadableImageError("Image bytes must not be empty.")

    expected_format = _MEDIA_TYPE_TO_FORMAT.get(media_type)
    if expected_format is None:
        raise UnreadableImageError(f"Unsupported image media type: {media_type}")

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)

            with BytesIO(image_bytes) as header_stream:
                with Image.open(header_stream) as header_img:
                    detected_format = (header_img.format or "").upper()
                    if detected_format != expected_format:
                        raise UnreadableImageError(
                            f"Declared media type {media_type} does not match detected format {detected_format or 'unknown'}."
                        )
                    width, height = header_img.size
                    if width <= 0 or height <= 0 or (width * height) > max_image_pixels:
                        raise UnreadableImageError(
                            f"Image dimensions exceed maximum allowed {max_image_pixels} pixels."
                        )
                    if (
                        getattr(header_img, "is_animated", False)
                        or getattr(header_img, "n_frames", 1) > 1
                    ):
                        raise UnreadableImageError(
                            "Animated or multi-frame images are not supported."
                        )
                    header_img.verify()

            with BytesIO(image_bytes) as decode_stream:
                with Image.open(decode_stream) as full_img:
                    width, height = full_img.size
                    if width <= 0 or height <= 0 or (width * height) > max_image_pixels:
                        raise UnreadableImageError(
                            f"Image dimensions exceed maximum allowed {max_image_pixels} pixels."
                        )
                    full_img.load()
                    oriented = ImageOps.exif_transpose(full_img)
                    try:
                        return oriented.copy()
                    finally:
                        if oriented is not full_img:
                            oriented.close()
    except UnreadableImageError:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise UnreadableImageError("Image exceeds maximum safe pixel limit.") from exc
    except (UnidentifiedImageError, SyntaxError, OSError, ValueError, EOFError) as exc:
        raise UnreadableImageError(
            "Image bytes are corrupt, truncated, or unreadable."
        ) from exc


def _percentile_from_histogram(histogram: list[int], quantile: float) -> int:
    total = sum(histogram)
    if total <= 0:
        return 0
    target = total * quantile
    cumulative = 0
    for bin_value, count in enumerate(histogram):
        cumulative += count
        if cumulative >= target:
            return bin_value
    return len(histogram) - 1


def _compute_blur_variance(gray_image: Image.Image) -> float:
    width, height = gray_image.size
    max_side = max(width, height)
    if max_side > BLUR_ANALYSIS_MAX_SIDE_PX:
        scale = BLUR_ANALYSIS_MAX_SIDE_PX / max_side
        resized = gray_image.resize(
            (max(1, int(width * scale)), max(1, int(height * scale))),
            Image.Resampling.BILINEAR,
        )
    else:
        resized = gray_image

    edges = resized.filter(_LAPLACIAN_KERNEL)
    return float(ImageStat.Stat(edges).var[0])


def assess_image_quality(
    image_bytes: bytes,
    media_type: AllowedMediaType,
    *,
    max_image_pixels: int = DEFAULT_MAX_IMAGE_PIXELS,
) -> list[QualityWarning]:
    """Run deterministic local Pillow quality checks on an image without modifying bytes.

    Checks EXIF-normalized resolution, darkness, overexposure, and blur.
    Raises `UnreadableImageError` on empty, corrupt, format-mismatched, or unsafe images.
    """
    oriented = _decode_oriented_image(
        image_bytes,
        media_type,
        max_image_pixels=max_image_pixels,
    )
    try:
        width, height = oriented.size
        grayscale = oriented.convert("L")
    finally:
        oriented.close()

    warnings_out: list[QualityWarning] = []

    long_side = max(width, height)
    short_side = min(width, height)
    if long_side < MIN_LONG_SIDE_PX or short_side < MIN_SHORT_SIDE_PX:
        warnings_out.append(
            QualityWarning(
                code=QualityWarningCode.LOW_RESOLUTION,
                guidance=GUIDANCE_LOW_RESOLUTION,
            )
        )

    histogram = grayscale.histogram()
    total_pixels = sum(histogram) or 1
    mean_luminance = float(ImageStat.Stat(grayscale).mean[0])
    dark_ratio = sum(histogram[: DARK_PIXEL_VALUE_CUTOFF + 1]) / total_pixels
    p90_luminance = _percentile_from_histogram(histogram, 0.90)
    clipped_white_ratio = sum(histogram[BRIGHT_PIXEL_VALUE_CUTOFF:]) / total_pixels

    if mean_luminance < DARK_MEAN_LUMINANCE_THRESHOLD or (
        dark_ratio >= DARK_PIXEL_RATIO_THRESHOLD
        and p90_luminance < DARK_P90_LUMINANCE_THRESHOLD
    ):
        warnings_out.append(
            QualityWarning(
                code=QualityWarningCode.TOO_DARK,
                guidance=GUIDANCE_TOO_DARK,
            )
        )

    if (
        clipped_white_ratio >= BRIGHT_CLIPPED_RATIO_THRESHOLD
        or mean_luminance > BRIGHT_MEAN_LUMINANCE_THRESHOLD
    ):
        warnings_out.append(
            QualityWarning(
                code=QualityWarningCode.TOO_BRIGHT,
                guidance=GUIDANCE_TOO_BRIGHT,
            )
        )

    if (
        mean_luminance >= MIN_ILLUMINATION_FOR_BLUR_CHECK
        and clipped_white_ratio < MAX_CLIPPED_RATIO_FOR_BLUR_CHECK
    ):
        blur_variance = _compute_blur_variance(grayscale)
        if blur_variance < BLUR_VARIANCE_THRESHOLD:
            warnings_out.append(
                QualityWarning(
                    code=QualityWarningCode.BLURRY,
                    guidance=GUIDANCE_BLURRY,
                )
            )

    return warnings_out
