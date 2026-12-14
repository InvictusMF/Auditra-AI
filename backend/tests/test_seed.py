"""PostgreSQL migration, canonical seed, and relational constraint tests."""

from __future__ import annotations

from datetime import datetime, timezone
import os

from alembic import command
import pytest
from sqlalchemy import func, inspect, select
from sqlalchemy.exc import IntegrityError

from auditra.config import get_settings
from auditra.db import build_session_factory, session_scope
from auditra.models import (
    AnalysisFinding,
    Audit,
    AuditRule,
    Checklist,
    ChecklistRule,
    Company,
    Evidence,
    Outlet,
)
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
    CANONICAL_RULE_ID,
    seed_canonical_batch1,
)
from tests.pg_helpers import build_alembic_config, truncate_all_tables


def test_alembic_downgrade_and_reupgrade_on_disposable_db(pg_test_url: str, pg_engine) -> None:
    prev = os.environ.get("AUDITRA_DATABASE_URL")
    os.environ["AUDITRA_DATABASE_URL"] = pg_test_url
    get_settings.cache_clear()
    try:
        cfg = build_alembic_config()
        command.downgrade(cfg, "base")
        assert inspect(pg_engine).get_table_names() == ["alembic_version"]

        command.upgrade(cfg, "head")
        tables = set(inspect(pg_engine).get_table_names())
        assert {
            "companies",
            "outlets",
            "checklists",
            "checklist_rules",
            "audits",
            "audit_rules",
            "evidence",
            "analysis_findings",
        }.issubset(tables)
        finding_cols = {
            col["name"] for col in inspect(pg_engine).get_columns("analysis_findings")
        }
        assert {
            "provider_finding_id",
            "attempt_count",
            "claim_token",
            "processing_started_at",
            "lease_expires_at",
            "completed_at",
        }.issubset(finding_cols)
    finally:
        if prev is None:
            os.environ.pop("AUDITRA_DATABASE_URL", None)
        else:
            os.environ["AUDITRA_DATABASE_URL"] = prev
        get_settings.cache_clear()


def test_canonical_seed_is_idempotent_and_preserves_evidence(pg_engine) -> None:
    truncate_all_tables(pg_engine)
    session_factory = build_session_factory(pg_engine)

    with session_scope(session_factory) as session:
        first_run = seed_canonical_batch1(session)
    assert all(first_run.values())

    with session_scope(session_factory) as session:
        second_run = seed_canonical_batch1(session)
    assert not any(second_run.values())

    with session_scope(session_factory) as session:
        assert session.scalar(select(func.count()).select_from(Company)) == 1
        assert session.scalar(select(func.count()).select_from(Outlet)) == 1
        assert session.scalar(select(func.count()).select_from(Checklist)) == 1
        assert session.scalar(select(func.count()).select_from(ChecklistRule)) == 1
        assert session.scalar(select(func.count()).select_from(Audit)) == 1
        assert session.scalar(select(func.count()).select_from(AuditRule)) == 1

        company = session.get(Company, CANONICAL_COMPANY_ID)
        outlet = session.get(Outlet, CANONICAL_OUTLET_ID)
        audit = session.get(Audit, CANONICAL_AUDIT_ID)
        audit_rule = session.get(AuditRule, (CANONICAL_AUDIT_ID, CANONICAL_RULE_ID))
        assert company is not None and company.name == CANONICAL_COMPANY_NAME
        assert outlet is not None
        assert outlet.name == CANONICAL_OUTLET_NAME
        assert outlet.city == CANONICAL_OUTLET_CITY
        assert outlet.assigned_dealer_user_id == CANONICAL_DEALER_USER_ID
        assert audit is not None
        assert audit.checklist_id == CANONICAL_CHECKLIST_ID
        assert audit.checklist_version == CANONICAL_CHECKLIST_VERSION
        assert audit.assigned_auditor_user_id == CANONICAL_AUDITOR_USER_ID
        assert audit.assigned_auditor_display_name == CANONICAL_AUDITOR_DISPLAY_NAME
        assert audit.status == "assigned"
        assert audit_rule is not None and audit_rule.latest_evidence_id is None

        # Simulate uploaded evidence and ensure repeated seeding does not reset it.
        ev = Evidence(
            evidence_id="ev_preserve_01",
            audit_id=CANONICAL_AUDIT_ID,
            rule_id=CANONICAL_RULE_ID,
            uploaded_by=CANONICAL_DEALER_USER_ID,
            media_type="image/jpeg",
            byte_size=1234,
            storage_key="ev_preserve_01.jpg",
            sha256_hex="a" * 64,
            upload_sequence=1,
            uploaded_at=datetime.now(timezone.utc),
        )
        session.add(ev)
        session.flush()
        audit_rule.latest_evidence_id = "ev_preserve_01"
        audit_rule.last_upload_sequence = 1

    with session_scope(session_factory) as session:
        third_run = seed_canonical_batch1(session)
    assert not any(third_run.values())

    with session_scope(session_factory) as session:
        preserved_rule = session.get(AuditRule, (CANONICAL_AUDIT_ID, CANONICAL_RULE_ID))
        assert preserved_rule is not None
        assert preserved_rule.latest_evidence_id == "ev_preserve_01"
        assert session.get(Evidence, "ev_preserve_01") is not None


def test_database_constraints_reject_invalid_status_outcome_and_cross_audit_links(
    pg_engine, seeded_pg
) -> None:
    session_factory = build_session_factory(pg_engine)

    # 1. Completed finding without proposed_outcome must fail CHECK constraint.
    with session_scope(session_factory) as session:
        session.add(
            Evidence(
                evidence_id="ev_chk_1",
                audit_id=CANONICAL_AUDIT_ID,
                rule_id=CANONICAL_RULE_ID,
                uploaded_by=CANONICAL_DEALER_USER_ID,
                media_type="image/jpeg",
                byte_size=100,
                storage_key="ev_chk_1.jpg",
                sha256_hex="b" * 64,
                upload_sequence=1,
            )
        )

    with pytest.raises(IntegrityError):
        with session_scope(session_factory) as session:
            session.add(
                AnalysisFinding(
                    finding_id="fnd_bad_completed",
                    evidence_id="ev_chk_1",
                    audit_id=CANONICAL_AUDIT_ID,
                    rule_id=CANONICAL_RULE_ID,
                    processing_status="completed",
                    proposed_outcome=None,
                    observation="Missing outcome.",
                    advisory_only=True,
                )
            )

    # 2. Pending finding with non-null proposed_outcome must fail CHECK constraint.
    with pytest.raises(IntegrityError):
        with session_scope(session_factory) as session:
            session.add(
                AnalysisFinding(
                    finding_id="fnd_bad_pending",
                    evidence_id="ev_chk_1",
                    audit_id=CANONICAL_AUDIT_ID,
                    rule_id=CANONICAL_RULE_ID,
                    processing_status="pending",
                    proposed_outcome="pass",
                    observation="Pending cannot carry outcome.",
                    advisory_only=True,
                )
            )

    # 3. Evidence referencing unassigned audit-rule must fail FK.
    with pytest.raises(IntegrityError):
        with session_scope(session_factory) as session:
            session.add(
                Evidence(
                    evidence_id="ev_bad_rule",
                    audit_id=CANONICAL_AUDIT_ID,
                    rule_id="rule_nonexistent",
                    uploaded_by=CANONICAL_DEALER_USER_ID,
                    media_type="image/jpeg",
                    byte_size=100,
                    storage_key="ev_bad_rule.jpg",
                    sha256_hex="c" * 64,
                    upload_sequence=1,
                )
            )

    # 4. Cross-audit latest_evidence_id pointer must fail composite FK.
    with session_scope(session_factory) as session:
        session.add(
            Audit(
                audit_id="aud_other_02",
                company_id=CANONICAL_COMPANY_ID,
                outlet_id=CANONICAL_OUTLET_ID,
                checklist_id=CANONICAL_CHECKLIST_ID,
                checklist_version=CANONICAL_CHECKLIST_VERSION,
                assigned_auditor_user_id=CANONICAL_AUDITOR_USER_ID,
                assigned_auditor_display_name=CANONICAL_AUDITOR_DISPLAY_NAME,
                status="assigned",
                due_at=datetime(2026, 12, 20, 18, 0, 0, tzinfo=timezone.utc),
            )
        )
        session.flush()
        session.add(
            AuditRule(
                audit_id="aud_other_02",
                rule_id=CANONICAL_RULE_ID,
                checklist_id=CANONICAL_CHECKLIST_ID,
                checklist_version=CANONICAL_CHECKLIST_VERSION,
                latest_evidence_id=None,
                last_upload_sequence=0,
            )
        )

    with pytest.raises(IntegrityError):
        with session_scope(session_factory) as session:
            other_rule = session.get(AuditRule, ("aud_other_02", CANONICAL_RULE_ID))
            assert other_rule is not None
            other_rule.latest_evidence_id = "ev_chk_1"
