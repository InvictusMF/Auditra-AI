"""Unit tests for private evidence filesystem storage and path safety."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import pytest

from auditra.services.storage import (
    EvidenceStorage,
    MissingEvidenceFileError,
    UnsafeStorageKeyError,
)


def test_save_and_retrieve_preserves_exact_bytes_with_opaque_key(tmp_path: Path) -> None:
    storage = EvidenceStorage(tmp_path / "evidence")
    payload = b"\xff\xd8\xff\xe0exact-evidence-bytes"

    key = storage.save_bytes("ev_test123456", ".jpg", payload)
    resolved = storage.get_existing_file_path(key)

    assert key == "ev_test123456.jpg"
    assert resolved.parent == (tmp_path / "evidence").resolve()
    assert resolved.read_bytes() == payload


@pytest.mark.parametrize(
    "bad_key",
    [
        "../secret.jpg",
        "..\\secret.jpg",
        "subdir/ev_123.jpg",
        "ev_123.exe",
        "ev_123.svg",
        "",
        "ev_123.jpg\x00.png",
    ],
)
def test_rejects_unsafe_storage_keys_and_path_traversal(
    tmp_path: Path, bad_key: str
) -> None:
    storage = EvidenceStorage(tmp_path / "evidence")

    with pytest.raises(UnsafeStorageKeyError):
        storage.resolve_safe_path(bad_key)


def test_missing_file_raises_missing_evidence_file_error(tmp_path: Path) -> None:
    storage = EvidenceStorage(tmp_path / "evidence")
    (tmp_path / "evidence").mkdir(parents=True, exist_ok=True)

    with pytest.raises(MissingEvidenceFileError):
        storage.get_existing_file_path("ev_missing123.jpg")


def test_delete_if_exists_removes_file_safely(tmp_path: Path) -> None:
    storage = EvidenceStorage(tmp_path / "evidence")
    key = storage.save_bytes("ev_cleanup", ".png", b"png-data")
    path = storage.get_existing_file_path(key)
    assert path.is_file()

    storage.delete_if_exists(key)
    assert not path.exists()


def test_concurrent_save_bytes_into_new_root_dir_succeeds_without_resolve_race(
    tmp_path: Path,
) -> None:
    storage = EvidenceStorage(tmp_path / "brand_new_root" / "evidence")

    def _save(i: int) -> str:
        return storage.save_bytes(f"ev_concurrent_{i}", ".jpg", f"bytes-{i}".encode())

    with ThreadPoolExecutor(max_workers=8) as pool:
        keys = list(pool.map(_save, range(16)))

    assert len(set(keys)) == 16
    for i, key in enumerate(keys):
        assert storage.get_existing_file_path(key).read_bytes() == f"bytes-{i}".encode()
