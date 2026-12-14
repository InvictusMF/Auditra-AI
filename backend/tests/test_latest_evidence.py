"""Tests for successive uploads, concurrent PostgreSQL uploads, and persistence across restarts."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient
from sqlalchemy import select

from auditra.api.dependencies import get_current_user_id
from auditra.db import build_engine, build_session_factory, session_scope
from auditra.main import create_app
from auditra.models import AnalysisFinding, AuditRule, Evidence
from auditra.seed import (
    CANONICAL_AUDITOR_USER_ID,
    CANONICAL_AUDIT_ID,
    CANONICAL_DEALER_USER_ID,
    CANONICAL_RULE_ID,
)
from tests.pg_helpers import make_image_bytes


def test_successive_uploads_keep_old_evidence_retrievable_and_pin_latest(seeded_pg) -> None:
    app = create_app(seeded_pg)
    app.dependency_overrides[get_current_user_id] = lambda: CANONICAL_DEALER_USER_ID
    client = TestClient(app)

    bytes_a = make_image_bytes("JPEG", color=(200, 10, 10))
    bytes_b = make_image_bytes("PNG", color=(10, 200, 10))

    resp_a = client.post(
        f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/{CANONICAL_RULE_ID}/evidence",
        files={"file": ("photo_a.jpg", bytes_a, "image/jpeg")},
    )
    assert resp_a.status_code == 201
    ev_a = resp_a.json()["evidence_id"]

    resp_b = client.post(
        f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/{CANONICAL_RULE_ID}/evidence",
        files={"file": ("photo_b.png", bytes_b, "image/png")},
    )
    assert resp_b.status_code == 201
    ev_b = resp_b.json()["evidence_id"]
    assert ev_a != ev_b

    # Simulate older upload A completing in DB later — latest_evidence_id & finding must remain B.
    engine = build_engine(seeded_pg)
    try:
        with session_scope(build_session_factory(engine)) as session:
            finding_a = session.execute(
                select(AnalysisFinding).where(AnalysisFinding.evidence_id == ev_a)
            ).scalar_one()
            finding_a.processing_status = "completed"
            finding_a.proposed_outcome = "fail"
            finding_a.observation = "Older upload A finished later."
    finally:
        engine.dispose()

    app.dependency_overrides[get_current_user_id] = lambda: CANONICAL_AUDITOR_USER_ID
    audit_body = client.get(f"/api/v1/audits/{CANONICAL_AUDIT_ID}").json()
    assert audit_body["rules"][0]["latest_evidence_id"] == ev_b

    finding_body = client.get(
        f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/{CANONICAL_RULE_ID}/finding"
    ).json()
    assert finding_body["evidence_id"] == ev_b
    assert finding_body["processing_status"] == "pending"
    assert finding_body["proposed_outcome"] is None

    # Both A and B remain privately retrievable with exact bytes
    assert client.get(f"/api/v1/evidence/{ev_a}/file").content == bytes_a
    assert client.get(f"/api/v1/evidence/{ev_b}/file").content == bytes_b


def test_evidence_and_latest_pointer_survive_app_and_engine_recreation(seeded_pg) -> None:
    app_one = create_app(seeded_pg)
    app_one.dependency_overrides[get_current_user_id] = lambda: CANONICAL_DEALER_USER_ID
    client_one = TestClient(app_one)

    raw_bytes = make_image_bytes("WEBP", size=(40, 30))
    upload_resp = client_one.post(
        f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/{CANONICAL_RULE_ID}/evidence",
        files={"file": ("persist.webp", raw_bytes, "image/webp")},
    )
    assert upload_resp.status_code == 201
    ev_id = upload_resp.json()["evidence_id"]
    app_one.state.engine.dispose()

    # Recreate brand-new FastAPI app + SQLAlchemy engine against the same DB & storage.
    app_two = create_app(seeded_pg)
    app_two.dependency_overrides[get_current_user_id] = lambda: CANONICAL_AUDITOR_USER_ID
    client_two = TestClient(app_two)
    try:
        audit_resp = client_two.get(f"/api/v1/audits/{CANONICAL_AUDIT_ID}")
        assert audit_resp.status_code == 200
        assert audit_resp.json()["rules"][0]["latest_evidence_id"] == ev_id

        file_resp = client_two.get(f"/api/v1/evidence/{ev_id}/file")
        assert file_resp.status_code == 200
        assert file_resp.content == raw_bytes

        finding_resp = client_two.get(
            f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/{CANONICAL_RULE_ID}/finding"
        )
        assert finding_resp.status_code == 200
        assert finding_resp.json()["evidence_id"] == ev_id
    finally:
        app_two.state.engine.dispose()


def test_concurrent_uploads_serialize_monotonic_sequences_in_postgresql(seeded_pg) -> None:
    app = create_app(seeded_pg)
    app.dependency_overrides[get_current_user_id] = lambda: CANONICAL_DEALER_USER_ID

    payloads = [
        make_image_bytes("JPEG", color=(i * 40, 50, 100)) for i in range(1, 6)
    ]

    def _upload(index: int) -> str:
        thread_client = TestClient(app)
        resp = thread_client.post(
            f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/{CANONICAL_RULE_ID}/evidence",
            files={"file": (f"concurrent_{index}.jpg", payloads[index], "image/jpeg")},
        )
        assert resp.status_code == 201, resp.text
        return resp.json()["evidence_id"]

    with ThreadPoolExecutor(max_workers=5) as pool:
        uploaded_ids = list(pool.map(_upload, range(len(payloads))))

    assert len(set(uploaded_ids)) == len(payloads)

    engine = build_engine(seeded_pg)
    try:
        with session_scope(build_session_factory(engine)) as session:
            rows = session.execute(
                select(Evidence)
                .where(
                    Evidence.audit_id == CANONICAL_AUDIT_ID,
                    Evidence.rule_id == CANONICAL_RULE_ID,
                )
                .order_by(Evidence.upload_sequence.asc())
            ).scalars().all()
            assert [row.upload_sequence for row in rows] == [1, 2, 3, 4, 5]

            rule = session.get(AuditRule, (CANONICAL_AUDIT_ID, CANONICAL_RULE_ID))
            assert rule is not None
            assert rule.last_upload_sequence == 5
            assert rule.latest_evidence_id == rows[-1].evidence_id
    finally:
        engine.dispose()
        app.state.engine.dispose()
