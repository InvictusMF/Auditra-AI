"""Private local filesystem storage for uploaded evidence photographs."""

from __future__ import annotations

import os
from pathlib import Path
import re
import threading
from uuid import uuid4

_SAFE_STORAGE_KEY_RE = re.compile(r"^[A-Za-z0-9_-]+\.(jpg|png|webp)$")
_MKDIR_LOCK = threading.Lock()


class StorageError(Exception):
    """Base error for private evidence storage failures."""


class UnsafeStorageKeyError(StorageError):
    """Raised when a storage reference violates path-safety invariants."""


class MissingEvidenceFileError(StorageError):
    """Raised when persisted evidence metadata lacks an underlying stored file."""


class EvidenceStorage:
    """Private filesystem store rooted outside any public static directory."""

    def __init__(self, root_dir: Path) -> None:
        self.root_dir = root_dir.resolve()

    def resolve_safe_path(self, storage_key: str) -> Path:
        """Validate and resolve a storage key strictly inside `root_dir`."""
        if not _SAFE_STORAGE_KEY_RE.fullmatch(storage_key):
            raise UnsafeStorageKeyError("Invalid evidence storage reference.")

        root = self.root_dir.resolve()
        candidate = root / storage_key
        if candidate.is_symlink():
            raise UnsafeStorageKeyError("Symlinked evidence storage paths are forbidden.")

        resolved = candidate.resolve()
        if resolved.parent != root or not resolved.is_relative_to(root):
            raise UnsafeStorageKeyError("Evidence storage path escapes private root.")
        return resolved

    def save_bytes(self, evidence_id: str, extension: str, data: bytes) -> str:
        """Atomically persist original image bytes and return the opaque storage key."""
        storage_key = f"{evidence_id}{extension}"
        if not _SAFE_STORAGE_KEY_RE.fullmatch(storage_key):
            raise UnsafeStorageKeyError("Invalid evidence storage reference.")

        try:
            with _MKDIR_LOCK:
                self.root_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise StorageError("Unable to initialize private evidence storage.") from exc

        final_path = self.resolve_safe_path(storage_key)

        tmp_name = f".{evidence_id}.{uuid4().hex[:8]}.tmp"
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

    def get_existing_file_path(self, storage_key: str) -> Path:
        """Return a validated existing file path inside the private storage root."""
        resolved = self.resolve_safe_path(storage_key)
        if not resolved.is_file():
            raise MissingEvidenceFileError("Stored evidence file is unavailable.")
        return resolved

    def delete_if_exists(self, storage_key: str) -> None:
        """Safely remove a stored file during confirmed rollback cleanup."""
        try:
            resolved = self.resolve_safe_path(storage_key)
            if resolved.is_file() and not resolved.is_symlink():
                resolved.unlink(missing_ok=True)
        except (StorageError, OSError):
            pass
