"""Durable private evidence and reference-image storage backends (Local & S3-compatible)."""

from __future__ import annotations

import base64
import hashlib
import os
from pathlib import Path
import re
import threading
from typing import Any, Protocol, runtime_checkable
from uuid import uuid4

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from auditra.config import Settings

_SAFE_STORAGE_KEY_RE = re.compile(r"^[A-Za-z0-9_-]+\.(jpg|png|webp|pdf)$")
_MKDIR_LOCK = threading.Lock()


class StorageError(Exception):
    """Base error for private evidence storage failures."""


class UnsafeStorageKeyError(StorageError):
    """Raised when a storage reference violates path-safety invariants."""


class MissingEvidenceFileError(StorageError):
    """Raised when persisted evidence metadata lacks an underlying stored object."""


class StorageIntegrityError(StorageError):
    """Raised when retrieved or written bytes fail SHA-256 verification."""


@runtime_checkable
class StorageBackend(Protocol):
    """Protocol for durable private object/file storage backends."""

    def put_bytes(
        self,
        storage_key: str,
        data: bytes,
        *,
        content_type: str | None = None,
        expected_sha256: str | None = None,
    ) -> str:
        """Persist bytes under an opaque validated key and return `storage_key`."""
        ...

    def get_bytes(
        self,
        storage_key: str,
        *,
        expected_sha256: str | None = None,
    ) -> bytes:
        """Read bytes for `storage_key`, verifying SHA-256 when provided."""
        ...

    def delete_if_exists(self, storage_key: str) -> None:
        """Safely delete `storage_key` during rollback or failed-operation cleanup."""
        ...

    def exists(self, storage_key: str) -> bool:
        """Return True if an object exists for `storage_key`."""
        ...


def validate_storage_key(storage_key: str) -> str:
    """Ensure storage key is strictly opaque and free of path traversal."""
    if not _SAFE_STORAGE_KEY_RE.fullmatch(storage_key):
        raise UnsafeStorageKeyError("Invalid evidence storage reference.")
    return storage_key


class EvidenceStorage:
    """Private local filesystem store rooted outside any public static directory."""

    def __init__(self, root_dir: Path) -> None:
        self.root_dir = root_dir.resolve()

    def resolve_safe_path(self, storage_key: str) -> Path:
        """Validate and resolve a storage key strictly inside `root_dir`."""
        validate_storage_key(storage_key)

        root = self.root_dir.resolve()
        candidate = root / storage_key
        if candidate.is_symlink():
            raise UnsafeStorageKeyError("Symlinked evidence storage paths are forbidden.")

        resolved = candidate.resolve()
        if resolved.parent != root or not resolved.is_relative_to(root):
            raise UnsafeStorageKeyError("Evidence storage path escapes private root.")
        return resolved

    def put_bytes(
        self,
        storage_key: str,
        data: bytes,
        *,
        content_type: str | None = None,
        expected_sha256: str | None = None,
    ) -> str:
        """Atomically persist bytes using temp file + fsync + replace."""
        del content_type
        if type(self).save_bytes is not EvidenceStorage.save_bytes:
            root_stem, ext = os.path.splitext(storage_key)
            return self.save_bytes(root_stem, ext, data)
        validate_storage_key(storage_key)
        if expected_sha256 is not None:
            actual = hashlib.sha256(data).hexdigest()
            if actual != expected_sha256:
                raise StorageIntegrityError("Uploaded bytes failed SHA-256 integrity verification.")

        try:
            with _MKDIR_LOCK:
                self.root_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise StorageError("Unable to initialize private evidence storage.") from exc

        final_path = self.resolve_safe_path(storage_key)
        tmp_name = f".{storage_key}.{uuid4().hex[:8]}.tmp"
        tmp_path = final_path.parent / tmp_name
        try:
            with open(tmp_path, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, final_path)
        except OSError as exc:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise StorageError("Failed to store uploaded evidence file.") from exc

        return storage_key

    def save_bytes(self, evidence_id: str, extension: str, data: bytes) -> str:
        """Batch 1 helper: persist original image bytes and return `<evidence_id><extension>`."""
        storage_key = f"{evidence_id}{extension}"
        return self.put_bytes(storage_key, data)

    def get_existing_file_path(self, storage_key: str) -> Path:
        """Return a validated existing file path inside the private storage root."""
        resolved = self.resolve_safe_path(storage_key)
        if not resolved.is_file():
            raise MissingEvidenceFileError("Stored evidence file is unavailable.")
        return resolved

    def get_bytes(
        self,
        storage_key: str,
        *,
        expected_sha256: str | None = None,
    ) -> bytes:
        """Read validated file bytes and enforce SHA-256 integrity when expected."""
        resolved = self.get_existing_file_path(storage_key)
        try:
            data = resolved.read_bytes()
        except OSError as exc:
            raise StorageError("Failed to read stored evidence file.") from exc

        if expected_sha256 is not None:
            actual = hashlib.sha256(data).hexdigest()
            if actual != expected_sha256:
                raise StorageIntegrityError("Stored evidence file failed SHA-256 verification.")
        return data

    def exists(self, storage_key: str) -> bool:
        """Return True if the validated storage key exists on disk."""
        resolved = self.resolve_safe_path(storage_key)
        return resolved.is_file()

    def delete_if_exists(self, storage_key: str) -> None:
        """Safely remove a stored file during confirmed rollback cleanup."""
        try:
            resolved = self.resolve_safe_path(storage_key)
            if resolved.is_file() and not resolved.is_symlink():
                resolved.unlink(missing_ok=True)
        except (StorageError, OSError):
            pass


LocalEvidenceStorage = EvidenceStorage


class S3CompatibleEvidenceStorage:
    """Private S3-compatible object storage backend using boto3 (never public URLs)."""

    def __init__(
        self,
        *,
        bucket: str,
        region: str = "us-east-1",
        endpoint_url: str | None = None,
        access_key_id: str | None = None,
        secret_access_key: str | None = None,
        prefix: str = "auditra",
        client: Any | None = None,
    ) -> None:
        cleaned_bucket = bucket.strip()
        if not cleaned_bucket:
            raise StorageError("S3 bucket name is required when storage_backend='s3'.")
        self.bucket = cleaned_bucket
        self.region = region.strip() or "us-east-1"
        self.endpoint_url = endpoint_url.strip() if endpoint_url else None
        self.prefix = prefix.strip("/")
        if client is not None:
            self._client = client
        else:
            kwargs: dict[str, Any] = {"region_name": self.region}
            if self.endpoint_url:
                kwargs["endpoint_url"] = self.endpoint_url
            if access_key_id is not None:
                kwargs["aws_access_key_id"] = access_key_id
            if secret_access_key is not None:
                kwargs["aws_secret_access_key"] = secret_access_key
            self._client = boto3.client("s3", **kwargs)

    def _object_key(self, storage_key: str) -> str:
        validate_storage_key(storage_key)
        if self.prefix:
            return f"{self.prefix}/{storage_key}"
        return storage_key

    def put_bytes(
        self,
        storage_key: str,
        data: bytes,
        *,
        content_type: str | None = None,
        expected_sha256: str | None = None,
    ) -> str:
        """Upload private object bytes with explicit SHA-256 verification."""
        object_key = self._object_key(storage_key)
        digest_bytes = hashlib.sha256(data).digest()
        actual_hex = digest_bytes.hex()
        if expected_sha256 is not None and actual_hex != expected_sha256:
            raise StorageIntegrityError("Uploaded bytes failed SHA-256 integrity verification.")

        b64_sha256 = base64.b64encode(digest_bytes).decode("ascii")
        try:
            self._client.put_object(
                Bucket=self.bucket,
                Key=object_key,
                Body=data,
                ContentType=content_type or "application/octet-stream",
                ChecksumSHA256=b64_sha256,
                Metadata={"sha256_hex": actual_hex},
            )
        except (ClientError, BotoCoreError) as exc:
            raise StorageError("Failed to store object in private S3-compatible storage.") from exc
        return storage_key

    def get_bytes(
        self,
        storage_key: str,
        *,
        expected_sha256: str | None = None,
    ) -> bytes:
        """Download private object bytes and verify exact SHA-256 digest."""
        object_key = self._object_key(storage_key)
        try:
            resp = self._client.get_object(Bucket=self.bucket, Key=object_key)
            body = resp["Body"]
            data = body.read()
        except ClientError as exc:
            error_code = str(exc.response.get("Error", {}).get("Code", ""))
            if error_code in {"NoSuchKey", "404", "NotFound"}:
                raise MissingEvidenceFileError("Stored evidence object is unavailable.") from exc
            raise StorageError("Failed to retrieve object from private S3-compatible storage.") from exc
        except (BotoCoreError, KeyError, OSError) as exc:
            raise StorageError("Failed to retrieve object from private S3-compatible storage.") from exc

        if expected_sha256 is not None:
            actual_hex = hashlib.sha256(data).hexdigest()
            if actual_hex != expected_sha256:
                raise StorageIntegrityError("Stored evidence object failed SHA-256 verification.")
        return data

    def exists(self, storage_key: str) -> bool:
        """Check whether an object exists in the private S3-compatible bucket."""
        object_key = self._object_key(storage_key)
        try:
            self._client.head_object(Bucket=self.bucket, Key=object_key)
            return True
        except ClientError as exc:
            error_code = str(exc.response.get("Error", {}).get("Code", ""))
            if error_code in {"NoSuchKey", "404", "NotFound"}:
                return False
            raise StorageError("Failed to verify object existence in S3-compatible storage.") from exc
        except BotoCoreError as exc:
            raise StorageError("Failed to verify object existence in S3-compatible storage.") from exc

    def delete_if_exists(self, storage_key: str) -> None:
        """Safely remove an object during confirmed rollback cleanup."""
        try:
            object_key = self._object_key(storage_key)
            self._client.delete_object(Bucket=self.bucket, Key=object_key)
        except (StorageError, ClientError, BotoCoreError):
            pass

    def create_presigned_put_url(
        self,
        storage_key: str,
        *,
        content_type: str,
        expires_in_seconds: int = 900,
    ) -> tuple[str, dict[str, str]]:
        """Generate a short-lived presigned S3 PUT URL for direct private staging uploads."""
        object_key = self._object_key(storage_key)
        try:
            url = self._client.generate_presigned_url(
                ClientMethod="put_object",
                Params={
                    "Bucket": self.bucket,
                    "Key": object_key,
                    "ContentType": content_type,
                },
                ExpiresIn=expires_in_seconds,
            )
        except (ClientError, BotoCoreError) as exc:
            raise StorageError("Failed to generate presigned staging upload URL.") from exc
        return str(url), {"Content-Type": content_type}


def build_storage_backend(settings: Settings) -> StorageBackend:
    """Instantiate the configured private storage backend without creating cloud resources."""
    if settings.storage_backend == "s3":
        if not settings.s3_bucket:
            raise StorageError(
                "AUDITRA_S3_BUCKET must be configured when AUDITRA_STORAGE_BACKEND=s3."
            )
        return S3CompatibleEvidenceStorage(
            bucket=settings.s3_bucket,
            region=settings.s3_region,
            endpoint_url=settings.s3_endpoint_url,
            access_key_id=settings.s3_access_key_id,
            secret_access_key=settings.s3_secret_access_key,
            prefix=settings.s3_prefix,
        )
    return LocalEvidenceStorage(settings.resolve_evidence_storage_dir())
