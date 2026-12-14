"""Integration tests for evidence upload, validation, private retrieval, and cleanup."""

from __future__ import annotations

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from auditra.api.dependencies import get_current_user_id, get_evidence_storage
from auditra.db import build_engine, build_session_factory, session_scope
from auditra.main import create_app
from auditra.models import AnalysisFinding, AuditRule, Evidence
from auditra.seed import (
    CANONICAL_AUDITOR_USER_ID,
    CANONICAL_AUDIT_ID,
    CANONICAL_DEALER_USER_ID,
    CANONICAL_RULE_ID,
)
from auditra.services.storage import EvidenceStorage, StorageError
from tests.pg_helpers import make_image_bytes, make_test_settings


@pytest.mark.parametrize(
    ("fmt", "filename", "media_type"),
    [
        ("JPEG", "counter.jpg", "image/jpeg"),
        ("PNG", "counter.png", "image/png"),
        ("WEBP", "counter.webp", "image/webp"),
    ],
)
def test_upload_accepts_jpeg_png_webp_and_private_retrieval_returns_exact_bytes(
    seeded_pg, fmt: str, filename: str, media_type: str
) -> None:
    app = create_app(seeded_pg)
    app.dependency_overrides[get_current_user_id] = lambda: CANONICAL_DEALER_USER_ID
    client = TestClient(app)
    raw_bytes = make_image_bytes(fmt, size=(48, 36))

    upload_resp = client.post(
        f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/{CANONICAL_RULE_ID}/evidence",
        files={"file": (filename, raw_bytes, media_type)},
    )

    assert upload_resp.status_code == 201
    receipt = upload_resp.json()
    evidence_id = receipt["evidence_id"]
    assert evidence_id.startswith("ev_")
    assert receipt["audit_id"] == CANONICAL_AUDIT_ID
    assert receipt["rule_id"] == CANONICAL_RULE_ID
    assert receipt["uploaded_by"] == CANONICAL_DEALER_USER_ID
    assert receipt["media_type"] == media_type
    assert receipt["byte_size"] == len(raw_bytes)
    assert receipt["private_url"] == f"/api/v1/evidence/{evidence_id}/file"
    assert receipt["processing_status"] == "pending"
    assert receipt["uploaded_at"].endswith("Z")

    # Retrieve as auditor
    app.dependency_overrides[get_current_user_id] = lambda: CANONICAL_AUDITOR_USER_ID
    file_resp = client.get(receipt["private_url"])
    assert file_resp.status_code == 200
    assert file_resp.headers["content-type"].startswith(media_type)
    assert file_resp.headers["cache-control"] == "private, no-store"
    assert file_resp.headers["x-content-type-options"] == "nosniff"
    assert file_resp.content == raw_bytes


def test_upload_rejects_invalid_empty_spoofed_oversized_and_missing_field(
    pg_test_url: str, seeded_pg, tmp_path
) -> None:
    app = create_app(seeded_pg)
    app.dependency_overrides[get_current_user_id] = lambda: CANONICAL_DEALER_USER_ID
    client = TestClient(app)
    url = f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/{CANONICAL_RULE_ID}/evidence"

    # Missing file field -> 422
    assert client.post(url).status_code == 422
    # Empty file -> 400
    assert client.post(url, files={"file": ("empty.jpg", b"", "image/jpeg")}).status_code == 400
    # Text masquerading as JPEG -> 400
    assert client.post(url, files={"file": ("fake.jpg", b"not an image", "image/jpeg")}).status_code == 400
    # GIF unsupported -> 415
    assert client.post(url, files={"file": ("anim.gif", make_image_bytes("GIF"), "image/gif")}).status_code == 415
    # MIME spoofing (PNG bytes claiming image/jpeg) -> 415
    assert client.post(url, files={"file": ("spoof.jpg", make_image_bytes("PNG"), "image/jpeg")}).status_code == 415
    # Unassigned rule -> 404
    assert (
        client.post(
            f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/rule_unassigned/evidence",
            files={"file": ("ok.jpg", make_image_bytes("JPEG"), "image/jpeg")},
        ).status_code
        == 404
    )

    # Size limit -> 413
    small_limit_settings = make_test_settings(
        database_url=pg_test_url,
        storage_dir=tmp_path / "small_limit",
        environment="test",
        max_upload_bytes=100,
    )
    small_app = create_app(small_limit_settings)
    small_app.dependency_overrides[get_current_user_id] = lambda: CANONICAL_DEALER_USER_ID
    small_client = TestClient(small_app)
    assert (
        small_client.post(
            url,
            files={"file": ("big.png", make_image_bytes("PNG", size=(128, 128)), "image/png")},
        ).status_code
        == 413
    )

    # Pixel limit -> 413
    pixel_limit_settings = make_test_settings(
        database_url=pg_test_url,
        storage_dir=tmp_path / "pixel_limit",
        environment="test",
        max_image_pixels=500,
    )
    pixel_app = create_app(pixel_limit_settings)
    pixel_app.dependency_overrides[get_current_user_id] = lambda: CANONICAL_DEALER_USER_ID
    pixel_client = TestClient(pixel_app)
    assert (
        pixel_client.post(
            url,
            files={"file": ("huge.png", make_image_bytes("PNG", size=(40, 40)), "image/png")},
        ).status_code
        == 413
    )

    # Verify failed uploads created zero evidence rows and kept latest_evidence_id null.
    engine = build_engine(seeded_pg)
    try:
        with session_scope(build_session_factory(engine)) as session:
            assert session.scalar(select(func.count()).select_from(Evidence)) == 0
            assert session.scalar(select(func.count()).select_from(AnalysisFinding)) == 0
            rule = session.get(AuditRule, (CANONICAL_AUDIT_ID, CANONICAL_RULE_ID))
            assert rule is not None and rule.latest_evidence_id is None
    finally:
        engine.dispose()


def test_storage_failure_leaves_database_unchanged(seeded_pg) -> None:
    class _FailingStorage(EvidenceStorage):
        def save_bytes(self, evidence_id: str, extension: str, data: bytes) -> str:
            raise StorageError("disk full")

    app = create_app(seeded_pg)
    app.dependency_overrides[get_current_user_id] = lambda: CANONICAL_DEALER_USER_ID
    app.dependency_overrides[get_evidence_storage] = lambda: _FailingStorage(
        seeded_pg.resolve_evidence_storage_dir()
    )
    client = TestClient(app)

    resp = client.post(
        f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/{CANONICAL_RULE_ID}/evidence",
        files={"file": ("counter.jpg", make_image_bytes("JPEG"), "image/jpeg")},
    )
    assert resp.status_code == 503

    engine = build_engine(seeded_pg)
    try:
        with session_scope(build_session_factory(engine)) as session:
            assert session.scalar(select(func.count()).select_from(Evidence)) == 0
            assert session.scalar(select(func.count()).select_from(AnalysisFinding)) == 0
    finally:
        engine.dispose()


def test_db_failure_after_storage_write_cleans_up_orphaned_file(seeded_pg, monkeypatch) -> None:
    app = create_app(seeded_pg)
    app.dependency_overrides[get_current_user_id] = lambda: CANONICAL_DEALER_USER_ID
    client = TestClient(app)

    from sqlalchemy.orm import Session

    orig_flush = Session.flush
    call_count = 0

    def _failing_second_flush(self, *args, **kwargs):
        nonlocal call_count
        call_count += 1
        if call_count == 2:
            raise SQLAlchemyError("simulated flush failure")
        return orig_flush(self, *args, **kwargs)

    monkeypatch.setattr(Session, "flush", _failing_second_flush)

    resp = client.post(
        f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/{CANONICAL_RULE_ID}/evidence",
        files={"file": ("counter.jpg", make_image_bytes("JPEG"), "image/jpeg")},
    )
    assert resp.status_code == 503
    storage_dir = seeded_pg.resolve_evidence_storage_dir()
    if storage_dir.exists():
        assert list(storage_dir.iterdir()) == []


def test_missing_underlying_file_returns_sanitized_500_without_path_leak(seeded_pg) -> None:
    app = create_app(seeded_pg)
    app.dependency_overrides[get_current_user_id] = lambda: CANONICAL_DEALER_USER_ID
    client = TestClient(app)

    upload_resp = client.post(
        f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/{CANONICAL_RULE_ID}/evidence",
        files={"file": ("counter.jpg", make_image_bytes("JPEG"), "image/jpeg")},
    )
    assert upload_resp.status_code == 201
    evidence_id = upload_resp.json()["evidence_id"]

    # Remove stored file directly on disk to simulate storage inconsistency.
    storage_dir = seeded_pg.resolve_evidence_storage_dir()
    for path in storage_dir.iterdir():
        path.unlink()

    resp = client.get(f"/api/v1/evidence/{evidence_id}/file")
    assert resp.status_code == 500
    assert resp.json()["detail"] == "Stored evidence file is unavailable."
    assert str(storage_dir) not in resp.text


def test_evidence_files_are_not_mounted_as_public_static_paths(seeded_pg) -> None:
    app = create_app(seeded_pg)
    app.dependency_overrides[get_current_user_id] = lambda: CANONICAL_DEALER_USER_ID
    client = TestClient(app)

    upload_resp = client.post(
        f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/{CANONICAL_RULE_ID}/evidence",
        files={"file": ("counter.jpg", make_image_bytes("JPEG"), "image/jpeg")},
    )
    evidence_id = upload_resp.json()["evidence_id"]

    for candidate in (
        f"/storage/evidence/{evidence_id}.jpg",
        f"/evidence/{evidence_id}.jpg",
        f"/static/{evidence_id}.jpg",
    ):
        assert client.get(candidate).status_code == 404


def test_chunked_oversized_upload_without_content_length_is_rejected_at_asgi_layer(
    pg_test_url: str, seeded_pg, tmp_path
) -> None:
    small_settings = make_test_settings(
        database_url=pg_test_url,
        storage_dir=tmp_path / "asgi_limit_storage",
        environment="test",
        max_upload_bytes=128,
    )
    app = create_app(small_settings)
    app.dependency_overrides[get_current_user_id] = lambda: CANONICAL_DEALER_USER_ID
    client = TestClient(app)

    def _chunked_body():
        yield b"--boundary\r\nContent-Disposition: form-data; name=\"file\"; filename=\"big.jpg\"\r\nContent-Type: image/jpeg\r\n\r\n"
        for _ in range(10):
            yield b"A" * 16_384
        yield b"\r\n--boundary--\r\n"

    resp = client.post(
        f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/{CANONICAL_RULE_ID}/evidence",
        headers={"Content-Type": "multipart/form-data; boundary=boundary"},
        content=_chunked_body(),
    )
    assert resp.status_code == 413
    app.state.engine.dispose()
