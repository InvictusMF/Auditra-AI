"""Strict server-side validation for uploaded photographic evidence."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
from io import BytesIO
from typing import BinaryIO
import warnings

from PIL import Image, UnidentifiedImageError

from auditra.vision.contracts import AllowedMediaType

_READ_CHUNK_SIZE = 64 * 1024

_FORMAT_TO_MEDIA_TYPE: dict[str, AllowedMediaType] = {
    "JPEG": "image/jpeg",
    "PNG": "image/png",
    "WEBP": "image/webp",
}

_MEDIA_TYPE_TO_EXTENSION: dict[AllowedMediaType, str] = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
}


class ImageValidationError(Exception):
    """Domain validation error mapped cleanly to an HTTP 4xx status."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


@dataclass(frozen=True, slots=True)
class ValidatedImage:
    """Validated original image bytes and verified metadata."""

    media_type: AllowedMediaType
    extension: str
    image_bytes: bytes
    byte_size: int
    sha256_hex: str
    width: int
    height: int


def _normalize_declared_media_type(raw_media_type: str | None) -> str | None:
    if raw_media_type is None:
        return None
    normalized = raw_media_type.split(";", 1)[0].strip().lower()
    return normalized or None


def read_bounded_bytes(stream: BinaryIO, max_bytes: int) -> bytes:
    """Read up to `max_bytes` from a binary stream without unbounded buffering."""
    chunks: list[bytes] = []
    total_bytes = 0
    while True:
        chunk = stream.read(min(_READ_CHUNK_SIZE, max_bytes - total_bytes + 1))
        if not chunk:
            break
        total_bytes += len(chunk)
        if total_bytes > max_bytes:
            raise ImageValidationError(
                413,
                f"Uploaded image exceeds the {max_bytes} byte limit.",
            )
        chunks.append(chunk)

    raw_bytes = b"".join(chunks)
    if not raw_bytes:
        raise ImageValidationError(400, "Uploaded image file is empty.")
    return raw_bytes


def validate_image_bytes(
    raw_bytes: bytes,
    *,
    declared_media_type: str | None,
    max_upload_bytes: int,
    max_image_pixels: int,
    allowed_media_types: frozenset[AllowedMediaType] | None = None,
) -> ValidatedImage:
    """Validate actual image bytes, dimensions, and declared MIME compatibility."""
    permitted_media_types = allowed_media_types or frozenset(_MEDIA_TYPE_TO_EXTENSION.keys())
    permitted_formats = {
        fmt for fmt, mt in _FORMAT_TO_MEDIA_TYPE.items() if mt in permitted_media_types
    }
    allowed_label = ", ".join(sorted(permitted_media_types))

    if not raw_bytes:
        raise ImageValidationError(400, "Uploaded image file is empty.")

    if len(raw_bytes) > max_upload_bytes:
        raise ImageValidationError(
            413,
            f"Uploaded image exceeds the {max_upload_bytes} byte limit.",
        )

    normalized_declared = _normalize_declared_media_type(declared_media_type)
    if (
        normalized_declared is not None
        and normalized_declared not in permitted_media_types
    ):
        raise ImageValidationError(
            415,
            f"Unsupported image media type. Allowed types: {allowed_label}.",
        )

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)

            with BytesIO(raw_bytes) as header_stream:
                with Image.open(header_stream) as header_img:
                    detected_format = (header_img.format or "").upper()
                    if detected_format not in permitted_formats:
                        raise ImageValidationError(
                            415,
                            f"Unsupported image format. Allowed types: {allowed_label}.",
                        )
                    width, height = header_img.size
                    if width <= 0 or height <= 0 or (width * height) > max_image_pixels:
                        raise ImageValidationError(
                            413,
                            f"Image dimensions exceed the {max_image_pixels} pixel limit.",
                        )
                    if (
                        getattr(header_img, "is_animated", False)
                        or getattr(header_img, "n_frames", 1) > 1
                    ):
                        raise ImageValidationError(
                            415,
                            "Animated or multi-frame images are not supported; upload a single static photograph.",
                        )
                    header_img.verify()

            with BytesIO(raw_bytes) as decode_stream:
                with Image.open(decode_stream) as full_img:
                    width, height = full_img.size
                    if width <= 0 or height <= 0 or (width * height) > max_image_pixels:
                        raise ImageValidationError(
                            413,
                            f"Image dimensions exceed the {max_image_pixels} pixel limit.",
                        )
                    full_img.load()

    except ImageValidationError:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise ImageValidationError(
            413,
            f"Image exceeds the {max_image_pixels} pixel limit.",
        ) from exc
    except (UnidentifiedImageError, SyntaxError, OSError, ValueError, EOFError) as exc:
        raise ImageValidationError(
            400,
            "Uploaded file is corrupt, truncated, or not a valid JPEG, PNG, or WebP image.",
        ) from exc

    detected_media_type = _FORMAT_TO_MEDIA_TYPE[detected_format]
    if normalized_declared is not None and normalized_declared != detected_media_type:
        raise ImageValidationError(
            415,
            "Declared media type does not match the detected image format.",
        )

    extension = _MEDIA_TYPE_TO_EXTENSION[detected_media_type]
    sha256_hex = hashlib.sha256(raw_bytes).hexdigest()
    return ValidatedImage(
        media_type=detected_media_type,
        extension=extension,
        image_bytes=raw_bytes,
        byte_size=len(raw_bytes),
        sha256_hex=sha256_hex,
        width=width,
        height=height,
    )
