"""Batch 2 Alembic upgrade verification from both empty DB and seeded Batch 1 (20261214_0002 -> 20261215_0003)."""

from __future__ import annotations

from datetime import datetime, timezone
import os
from uuid import uuid4

from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.engine import make_url

from auditra.config import get_settings
from auditra.db import build_session_factory, session_scope
from auditra.main import create_app
from auditra.models import Account, Audit, AuditRule, Company, Evidence, Outlet
from auditra.seed import (
    CANONICAL_AUDITOR_DISPLAY_NAME,
    CANONICAL_AUDITOR_USER_ID,
    CANONICAL_AUDIT_ID,
    CANONICAL_CHECKLIST_ID,
    CANONICAL_CHECKLIST_VERSION,
    CANONICAL_COMPANY_ID,
    CANONICAL_COMPANY_NAME,
    CANONICAL_DEALER_USER_ID,
    CANONICAL_OUTLET_CITY,
    CANONICAL_OUTLET_ID,
    CANONICAL_OUTLET_NAME,
    CANONICAL_RULE_CRITERION,
    CANONICAL_RULE_ID,
    CANONICAL_RULE_REQUIRED_VIEW,
    CANONICAL_RULE_TITLE,
    seed_canonical_batch1,
    seed_canonical_batch2,
)
from auditra.services.auth import hash_password
from tests.b2_helpers import login_client
from tests.pg_helpers import build_alembic_config, make_image_bytes, make_test_settings


def test_additive_batch2_migration_preserves_batch1_data_and_webp_evidence(
    pg_test_url: str, tmp_path
) -> None:
    base_url = make_url(pg_test_url)
    temp_db_name = f"auditra_mig_{uuid4().hex[:8]}"
    admin_url = base_url.set(database="postgres")
    mig_url = base_url.set(database=temp_db_name)

    admin_engine = create_engine(admin_url, isolation_level="AUTOCOMMIT", future=True)
    with admin_engine.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{temp_db_name}"'))

    prev_env = os.environ.get("AUDITRA_DATABASE_URL")
    mig_url_str = mig_url.render_as_string(hide_password=False)
    os.environ["AUDITRA_DATABASE_URL"] = mig_url_str
    get_settings.cache_clear()
    try:
        cfg = build_alembic_config()
        # 1. Start at Batch 1 revision 20261214_0002 on clean disposable DB
        command.upgrade(cfg, "20261214_0002")

        mig_engine = create_engine(mig_url_str, future=True)
        storage_dir = tmp_path / "mig_webp_storage"
        storage_dir.mkdir(parents=True, exist_ok=True)
        webp_bytes = make_image_bytes("WEBP")
        import hashlib

        webp_sha = hashlib.sha256(webp_bytes).hexdigest()
        (storage_dir / "ev_legacy_webp_1.webp").write_bytes(webp_bytes)

        # Populate representative Batch 1 canonical data + legacy WebP evidence via raw SQL
        with mig_engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO companies (company_id, name) VALUES (:cid, :cname)"
                ),
                {"cid": CANONICAL_COMPANY_ID, "cname": CANONICAL_COMPANY_NAME},
            )
            conn.execute(
                text(
                    "INSERT INTO outlets (outlet_id, company_id, name, city, assigned_dealer_user_id) "
                    "VALUES (:oid, :cid, :oname, :city, :did)"
                ),
                {
                    "oid": CANONICAL_OUTLET_ID,
                    "cid": CANONICAL_COMPANY_ID,
                    "oname": CANONICAL_OUTLET_NAME,
                    "city": CANONICAL_OUTLET_CITY,
                    "did": CANONICAL_DEALER_USER_ID,
                },
            )
            conn.execute(
                text("INSERT INTO checklists (checklist_id, version) VALUES (:ckid, :ver)"),
                {"ckid": CANONICAL_CHECKLIST_ID, "ver": CANONICAL_CHECKLIST_VERSION},
            )
            conn.execute(
                text(
                    "INSERT INTO checklist_rules "
                    "(checklist_id, version, rule_id, title, criterion, required_view, evidence_required, display_order) "
                    "VALUES (:ckid, :ver, :rid, :title, :crit, :view, true, 1)"
                ),
                {
                    "ckid": CANONICAL_CHECKLIST_ID,
                    "ver": CANONICAL_CHECKLIST_VERSION,
                    "rid": CANONICAL_RULE_ID,
                    "title": CANONICAL_RULE_TITLE,
                    "crit": CANONICAL_RULE_CRITERION,
                    "view": CANONICAL_RULE_REQUIRED_VIEW,
                },
            )
            conn.execute(
                text(
                    "INSERT INTO audits "
                    "(audit_id, company_id, outlet_id, checklist_id, checklist_version, assigned_auditor_user_id, assigned_auditor_display_name, status, due_at) "
                    "VALUES (:aid, :cid, :oid, :ckid, :ver, :auid, :aname, 'assigned', :due)"
                ),
                {
                    "aid": CANONICAL_AUDIT_ID,
                    "cid": CANONICAL_COMPANY_ID,
                    "oid": CANONICAL_OUTLET_ID,
                    "ckid": CANONICAL_CHECKLIST_ID,
                    "ver": CANONICAL_CHECKLIST_VERSION,
                    "auid": CANONICAL_AUDITOR_USER_ID,
                    "aname": CANONICAL_AUDITOR_DISPLAY_NAME,
                    "due": datetime(2026, 12, 18, 18, 0, tzinfo=timezone.utc),
                },
            )
            conn.execute(
                text(
                    "INSERT INTO audit_rules "
                    "(audit_id, rule_id, checklist_id, checklist_version, last_upload_sequence) "
                    "VALUES (:aid, :rid, :ckid, :ver, 1)"
                ),
                {
                    "aid": CANONICAL_AUDIT_ID,
                    "rid": CANONICAL_RULE_ID,
                    "ckid": CANONICAL_CHECKLIST_ID,
                    "ver": CANONICAL_CHECKLIST_VERSION,
                },
            )
            conn.execute(
                text(
                    "INSERT INTO evidence "
                    "(evidence_id, audit_id, rule_id, uploaded_by, media_type, byte_size, storage_key, sha256_hex, upload_sequence) "
                    "VALUES ('ev_legacy_webp_1', :aid, :rid, :did, 'image/webp', :bsize, 'ev_legacy_webp_1.webp', :sha, 1)"
                ),
                {
                    "aid": CANONICAL_AUDIT_ID,
                    "rid": CANONICAL_RULE_ID,
                    "did": CANONICAL_DEALER_USER_ID,
                    "bsize": len(webp_bytes),
                    "sha": webp_sha,
                },
            )
            conn.execute(
                text(
                    "UPDATE audit_rules SET latest_evidence_id = 'ev_legacy_webp_1' "
                    "WHERE audit_id = :aid AND rule_id = :rid"
                ),
                {"aid": CANONICAL_AUDIT_ID, "rid": CANONICAL_RULE_ID},
            )

        # 2. Apply additive Batch 2 migration 20261215_0003 and verify zero schema drift
        command.upgrade(cfg, "head")
        command.check(cfg)

        tables = set(inspect(mig_engine).get_table_names())
        assert {
            "accounts",
            "auth_sessions",
            "activation_tokens",
            "login_rate_limits",
            "reference_images",
            "submissions",
            "submission_evidence",
            "na_requests",
            "analysis_jobs",
            "human_review_decisions",
            "retake_requests",
            "audit_events",
        }.issubset(tables)

        sf = build_session_factory(mig_engine)
        with session_scope(sf) as session:
            # Verify backfilled pending_activation accounts, outlet code, frozen rule snapshot & preserved evidence
            dealer_acct = session.get(Account, CANONICAL_DEALER_USER_ID)
            auditor_acct = session.get(Account, CANONICAL_AUDITOR_USER_ID)
            assert dealer_acct is not None and dealer_acct.status == "pending_activation"
            assert auditor_acct is not None and auditor_acct.status == "pending_activation"
            outlet = session.get(Outlet, CANONICAL_OUTLET_ID)
            assert outlet is not None and outlet.code == "VOL-S17"
            ar = session.get(AuditRule, (CANONICAL_AUDIT_ID, CANONICAL_RULE_ID))
            assert ar is not None and ar.title_snapshot == CANONICAL_RULE_TITLE
            assert ar.latest_evidence_id == "ev_legacy_webp_1"

            # Activate canonical dealer & verify legacy Batch 1 WebP retrieval remains compatible
            dealer_acct.email = "dealer.s17@voltra.example"
            dealer_acct.status = "active"
            dealer_acct.password_hash = hash_password("LegacyWebpPass123!")

            # Ensure idempotent seed preserves historical rows cleanly
            seed_canonical_batch1(session)
            seed_canonical_batch2(session)
            assert session.get(Evidence, "ev_legacy_webp_1") is not None

        mig_settings = make_test_settings(
            database_url=mig_url_str,
            storage_dir=storage_dir,
            environment="test",
        )
        app = create_app(mig_settings)
        client = TestClient(app)
        login_client(client, email="dealer.s17@voltra.example", password="LegacyWebpPass123!")
        webp_res = client.get("/api/v1/evidence/ev_legacy_webp_1/file")
        assert webp_res.status_code == 200
        assert webp_res.content == webp_bytes
        assert webp_res.headers["content-type"] == "image/webp"
        app.state.engine.dispose()
        mig_engine.dispose()
    finally:
        if prev_env is None:
            os.environ.pop("AUDITRA_DATABASE_URL", None)
        else:
            os.environ["AUDITRA_DATABASE_URL"] = prev_env
        get_settings.cache_clear()
        with admin_engine.connect() as conn:
            conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    f"WHERE datname = '{temp_db_name}' AND pid <> pg_backend_pid()"
                )
            )
            conn.execute(text(f'DROP DATABASE IF EXISTS "{temp_db_name}"'))
        admin_engine.dispose()
