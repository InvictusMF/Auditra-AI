"""Authorization boundary and environment-gating tests."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi.testclient import TestClient

from auditra.api.dependencies import get_current_user_id
from auditra.db import build_engine, build_session_factory, session_scope
from auditra.main import create_app
from auditra.models import Account, Audit, AuditRule, Company, Outlet
from auditra.seed import (
    CANONICAL_AUDITOR_USER_ID,
    CANONICAL_AUDIT_ID,
    CANONICAL_CHECKLIST_ID,
    CANONICAL_CHECKLIST_VERSION,
    CANONICAL_COMPANY_ID,
    CANONICAL_DEALER_USER_ID,
    CANONICAL_RULE_ID,
)
from tests.pg_helpers import make_image_bytes, make_test_settings


def test_development_header_works_in_development_and_blocks_unknown_identity(
    pg_test_url: str, seeded_pg, tmp_path
) -> None:
    # Batch 2 fails closed unless AUDITRA_ALLOW_DEV_HEADER_AUTH=true is explicitly opted in.
    dev_disabled = make_test_settings(
        database_url=pg_test_url,
        storage_dir=tmp_path / "dev_disabled_storage",
        environment="development",
        allow_dev_header_auth=False,
    )
    assert (
        TestClient(create_app(dev_disabled))
        .get(
            f"/api/v1/audits/{CANONICAL_AUDIT_ID}",
            headers={"X-Auditra-User-Id": CANONICAL_DEALER_USER_ID},
        )
        .status_code
        == 401
    )

    dev_settings = make_test_settings(
        database_url=pg_test_url,
        storage_dir=tmp_path / "dev_storage",
        environment="development",
        allow_dev_header_auth=True,
    )
    app = create_app(dev_settings)
    client = TestClient(app)

    # Missing header -> 401
    assert client.get(f"/api/v1/audits/{CANONICAL_AUDIT_ID}").status_code == 401

    # Unknown user -> 403
    assert (
        client.get(
            f"/api/v1/audits/{CANONICAL_AUDIT_ID}",
            headers={"X-Auditra-User-Id": "usr_stranger"},
        ).status_code
        == 403
    )

    # Valid dealer -> 200
    assert (
        client.get(
            f"/api/v1/audits/{CANONICAL_AUDIT_ID}",
            headers={"X-Auditra-User-Id": CANONICAL_DEALER_USER_ID},
        ).status_code
        == 200
    )

    # Health endpoints remain open without headers
    assert client.get("/health/live").status_code == 200


def test_production_and_test_modes_reject_development_identity_header(
    pg_test_url: str, seeded_pg, tmp_path
) -> None:
    for env in ("production", "test"):
        settings = make_test_settings(
            database_url=pg_test_url,
            storage_dir=tmp_path / f"{env}_storage",
            environment=env,
        )
        app = create_app(settings)
        client = TestClient(app)

        resp = client.get(
            f"/api/v1/audits/{CANONICAL_AUDIT_ID}",
            headers={"X-Auditra-User-Id": CANONICAL_DEALER_USER_ID},
        )
        assert resp.status_code == 401


def test_auditor_cannot_upload_evidence_and_role_header_is_ignored(
    pg_test_url: str, seeded_pg, tmp_path
) -> None:
    dev_settings = make_test_settings(
        database_url=pg_test_url,
        storage_dir=tmp_path / "role_storage",
        environment="development",
        allow_dev_header_auth=True,
    )
    app = create_app(dev_settings)
    client = TestClient(app)

    resp = client.post(
        f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/{CANONICAL_RULE_ID}/evidence",
        headers={
            "X-Auditra-User-Id": CANONICAL_AUDITOR_USER_ID,
            "X-Auditra-Role": "dealer",
        },
        files={"file": ("counter.jpg", make_image_bytes("JPEG"), "image/jpeg")},
    )
    assert resp.status_code == 403


def test_cross_outlet_and_cross_audit_access_is_denied(seeded_pg) -> None:
    engine = build_engine(seeded_pg)
    try:
        with session_scope(build_session_factory(engine)) as session:
            session.add(Company(company_id="comp_other", name="Other Retail"))
            session.add(
                Account(
                    user_id="usr_dealer_other",
                    email="other.dealer@other.example",
                    full_name="Other Dealer",
                    role="DEALER",
                    status="active",
                )
            )
            session.add(
                Account(
                    user_id="usr_auditor_other",
                    email="other.auditor@other.example",
                    full_name="Other Auditor",
                    role="AUDITOR",
                    status="active",
                )
            )
            session.flush()
            session.add(
                Outlet(
                    outlet_id="outlet_other_01",
                    company_id="comp_other",
                    code="OTH-01",
                    name="Other Outlet",
                    city="Pune",
                    status="active",
                    assigned_dealer_user_id="usr_dealer_other",
                )
            )
            session.flush()
            session.add(
                Audit(
                    audit_id="aud_other_outlet",
                    company_id="comp_other",
                    outlet_id="outlet_other_01",
                    checklist_id=CANONICAL_CHECKLIST_ID,
                    checklist_version=CANONICAL_CHECKLIST_VERSION,
                    assigned_auditor_user_id="usr_auditor_other",
                    assigned_auditor_display_name="Other Auditor",
                    status="assigned",
                    due_at=datetime(2026, 12, 20, 18, 0, 0, tzinfo=timezone.utc),
                )
            )
            session.flush()
            session.add(
                AuditRule(
                    audit_id="aud_other_outlet",
                    rule_id=CANONICAL_RULE_ID,
                    checklist_id=CANONICAL_CHECKLIST_ID,
                    checklist_version=CANONICAL_CHECKLIST_VERSION,
                    latest_evidence_id=None,
                    last_upload_sequence=0,
                )
            )
    finally:
        engine.dispose()

    app = create_app(seeded_pg)
    app.dependency_overrides[get_current_user_id] = lambda: CANONICAL_DEALER_USER_ID
    client = TestClient(app)

    # Canonical dealer uploads evidence on canonical audit
    upload_resp = client.post(
        f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/{CANONICAL_RULE_ID}/evidence",
        files={"file": ("counter.jpg", make_image_bytes("JPEG"), "image/jpeg")},
    )
    assert upload_resp.status_code == 201
    ev_id = upload_resp.json()["evidence_id"]

    # Unrelated dealer and unrelated auditor are denied on canonical audit, evidence, and finding
    for outsider in ("usr_dealer_other", "usr_auditor_other"):
        app.dependency_overrides[get_current_user_id] = lambda uid=outsider: uid
        assert client.get(f"/api/v1/audits/{CANONICAL_AUDIT_ID}").status_code == 403
        assert client.get(f"/api/v1/evidence/{ev_id}/file").status_code == 403
        assert (
            client.get(
                f"/api/v1/audits/{CANONICAL_AUDIT_ID}/rules/{CANONICAL_RULE_ID}/finding"
            ).status_code
            == 403
        )

    # Canonical dealer/auditor cannot access the other outlet's audit
    for canonical_user in (CANONICAL_DEALER_USER_ID, CANONICAL_AUDITOR_USER_ID):
        app.dependency_overrides[get_current_user_id] = lambda uid=canonical_user: uid
        assert client.get("/api/v1/audits/aud_other_outlet").status_code == 403
