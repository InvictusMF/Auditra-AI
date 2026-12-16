"""Batch 2 unit/integration tests for LocalEvidenceStorage and S3CompatibleEvidenceStorage."""

from __future__ import annotations

import base64
import hashlib

import boto3
from botocore.response import StreamingBody
from botocore.stub import ANY, Stubber
import pytest

from auditra.config import Settings
from auditra.services.storage import (
    LocalEvidenceStorage,
    MissingEvidenceFileError,
    S3CompatibleEvidenceStorage,
    StorageError,
    StorageIntegrityError,
    UnsafeStorageKeyError,
    build_storage_backend,
)


def test_local_storage_atomic_write_integrity_and_traversal_guards(tmp_path) -> None:
    store = LocalEvidenceStorage(tmp_path / "local_store")
    payload = b"hello-evidence-bytes"
    digest = hashlib.sha256(payload).hexdigest()

    assert store.put_bytes("ev_001.jpg", payload, expected_sha256=digest) == "ev_001.jpg"
    assert store.exists("ev_001.jpg") is True
    assert store.get_bytes("ev_001.jpg", expected_sha256=digest) == payload

    with pytest.raises(StorageIntegrityError):
        store.put_bytes("ev_bad.jpg", payload, expected_sha256="0" * 64)
    assert store.exists("ev_bad.jpg") is False

    # Corrupt file on disk triggers StorageIntegrityError
    store.resolve_safe_path("ev_001.jpg").write_bytes(b"tampered")
    with pytest.raises(StorageIntegrityError):
        store.get_bytes("ev_001.jpg", expected_sha256=digest)

    with pytest.raises(UnsafeStorageKeyError):
        store.put_bytes("../escape.jpg", payload)

    store.delete_if_exists("ev_001.jpg")
    assert store.exists("ev_001.jpg") is False


def test_s3_compatible_storage_put_get_exists_delete_with_botocore_stub(tmp_path) -> None:
    s3_client = boto3.client(
        "s3",
        region_name="ap-south-1",
        endpoint_url="https://s3.local.example",
        aws_access_key_id="test_access",
        aws_secret_access_key="test_secret",
    )
    backend = S3CompatibleEvidenceStorage(
        bucket="auditra-private",
        region="ap-south-1",
        endpoint_url="https://s3.local.example",
        prefix="evidence-prefix",
        client=s3_client,
    )

    payload = b"private-image-payload-bytes"
    digest_bytes = hashlib.sha256(payload).digest()
    digest_hex = digest_bytes.hex()
    b64_sha256 = base64.b64encode(digest_bytes).decode("ascii")

    with Stubber(s3_client) as stubber:
        stubber.add_response(
            "put_object",
            {"ETag": '"stubbed-etag"'},
            expected_params={
                "Bucket": "auditra-private",
                "Key": "evidence-prefix/ev_s3_01.jpg",
                "Body": payload,
                "ContentType": "image/jpeg",
                "ChecksumSHA256": b64_sha256,
                "Metadata": {"sha256_hex": digest_hex},
            },
        )
        assert (
            backend.put_bytes(
                "ev_s3_01.jpg",
                payload,
                content_type="image/jpeg",
                expected_sha256=digest_hex,
            )
            == "ev_s3_01.jpg"
        )

        # Valid get_object passes SHA-256 verification
        import io

        stubber.add_response(
            "get_object",
            {"Body": StreamingBody(io.BytesIO(payload), len(payload))},
            expected_params={
                "Bucket": "auditra-private",
                "Key": "evidence-prefix/ev_s3_01.jpg",
            },
        )
        assert backend.get_bytes("ev_s3_01.jpg", expected_sha256=digest_hex) == payload

        # Tampered get_object bytes fail SHA-256 verification regardless of ETag
        tampered = b"corrupted-remote-bytes"
        stubber.add_response(
            "get_object",
            {"Body": StreamingBody(io.BytesIO(tampered), len(tampered))},
            expected_params={
                "Bucket": "auditra-private",
                "Key": "evidence-prefix/ev_s3_01.jpg",
            },
        )
        with pytest.raises(StorageIntegrityError):
            backend.get_bytes("ev_s3_01.jpg", expected_sha256=digest_hex)

        # Missing object maps to MissingEvidenceFileError
        stubber.add_client_error(
            "get_object",
            service_error_code="NoSuchKey",
            expected_params={"Bucket": "auditra-private", "Key": "evidence-prefix/ev_missing.jpg"},
        )
        with pytest.raises(MissingEvidenceFileError):
            backend.get_bytes("ev_missing.jpg")

        # head_object and delete_object
        stubber.add_response(
            "head_object",
            {},
            expected_params={"Bucket": "auditra-private", "Key": "evidence-prefix/ev_s3_01.jpg"},
        )
        assert backend.exists("ev_s3_01.jpg") is True

        stubber.add_client_error(
            "head_object",
            service_error_code="404",
            expected_params={"Bucket": "auditra-private", "Key": "evidence-prefix/ev_missing.jpg"},
        )
        assert backend.exists("ev_missing.jpg") is False

        stubber.add_response(
            "delete_object",
            {},
            expected_params={"Bucket": "auditra-private", "Key": "evidence-prefix/ev_s3_01.jpg"},
        )
        backend.delete_if_exists("ev_s3_01.jpg")
        stubber.assert_no_pending_responses()

    # Config factory rejects s3 backend without bucket and selects Local by default
    with pytest.raises(StorageError):
        build_storage_backend(
            Settings(storage_backend="s3", s3_bucket=None, evidence_storage_dir=tmp_path)
        )
    local_built = build_storage_backend(Settings(storage_backend="local", evidence_storage_dir=tmp_path))
    assert isinstance(local_built, LocalEvidenceStorage)
