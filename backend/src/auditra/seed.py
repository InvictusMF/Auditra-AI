"""Idempotent canonical Batch 1 seed command for Auditra AI."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import literal
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from auditra.config import Settings, get_settings
from auditra.db import build_engine, build_session_factory, session_scope
from auditra.models import (
    Audit,
    AuditRule,
    Checklist,
    ChecklistRule,
    Company,
    Outlet,
)

CANONICAL_COMPANY_ID = "comp_voltra"
CANONICAL_COMPANY_NAME = "Voltra Electronics Retail"

CANONICAL_OUTLET_ID = "outlet_voltra_s17"
CANONICAL_OUTLET_NAME = "Voltra Electronics - Sector 17 Flagship"
CANONICAL_OUTLET_CITY = "Chandigarh"
CANONICAL_DEALER_USER_ID = "usr_dealer_s17"

CANONICAL_CHECKLIST_ID = "chk_retail_compliance"
CANONICAL_CHECKLIST_VERSION = "1.0.0"

CANONICAL_RULE_ID = "rule_counter_unobstructed"
CANONICAL_RULE_TITLE = "Counter Unobstructed"
CANONICAL_RULE_CRITERION = (
    "The entire checkout and service counter surface and its direct customer "
    "approach path must remain clear of boxes, promotional standees, loose "
    "cables, and temporary clutter."
)
CANONICAL_RULE_REQUIRED_VIEW = (
    "Full checkout counter and unobstructed customer approach captured in one frame."
)

CANONICAL_AUDIT_ID = "aud_2026_12_voltra_s17"
CANONICAL_AUDIT_STATUS = "assigned"
CANONICAL_AUDIT_DUE_AT = datetime(2026, 12, 18, 18, 0, 0, tzinfo=timezone.utc)
CANONICAL_AUDITOR_USER_ID = "usr_auditor_01"
CANONICAL_AUDITOR_DISPLAY_NAME = "Rohan Kulkarni"


def _insert_if_missing(
    session: Session,
    model: type,
    pk_values: object,
    values: dict[str, object],
) -> bool:
    """Insert a canonical record without modifying existing operational state."""
    bind = session.get_bind()
    if bind is not None and bind.dialect.name == "postgresql":
        stmt = (
            pg_insert(model)
            .values(**values)
            .on_conflict_do_nothing()
            .returning(literal(1))
        )
        result = session.execute(stmt)
        return result.first() is not None

    if session.get(model, pk_values) is not None:
        return False
    session.add(model(**values))
    session.flush()
    return True


def seed_canonical_batch1(session: Session) -> dict[str, bool]:
    """Idempotently insert the canonical Batch 1 audit and checklist records.

    Returns a mapping indicating whether each canonical entity was newly created.
    Existing operational records (such as latest_evidence_id, evidence uploads,
    or findings) are never overwritten or reset.
    """
    created = {
        "company": _insert_if_missing(
            session,
            Company,
            CANONICAL_COMPANY_ID,
            {
                "company_id": CANONICAL_COMPANY_ID,
                "name": CANONICAL_COMPANY_NAME,
            },
        ),
        "outlet": _insert_if_missing(
            session,
            Outlet,
            CANONICAL_OUTLET_ID,
            {
                "outlet_id": CANONICAL_OUTLET_ID,
                "company_id": CANONICAL_COMPANY_ID,
                "name": CANONICAL_OUTLET_NAME,
                "city": CANONICAL_OUTLET_CITY,
                "assigned_dealer_user_id": CANONICAL_DEALER_USER_ID,
            },
        ),
        "checklist": _insert_if_missing(
            session,
            Checklist,
            (CANONICAL_CHECKLIST_ID, CANONICAL_CHECKLIST_VERSION),
            {
                "checklist_id": CANONICAL_CHECKLIST_ID,
                "version": CANONICAL_CHECKLIST_VERSION,
            },
        ),
        "checklist_rule": _insert_if_missing(
            session,
            ChecklistRule,
            (
                CANONICAL_CHECKLIST_ID,
                CANONICAL_CHECKLIST_VERSION,
                CANONICAL_RULE_ID,
            ),
            {
                "checklist_id": CANONICAL_CHECKLIST_ID,
                "version": CANONICAL_CHECKLIST_VERSION,
                "rule_id": CANONICAL_RULE_ID,
                "title": CANONICAL_RULE_TITLE,
                "criterion": CANONICAL_RULE_CRITERION,
                "required_view": CANONICAL_RULE_REQUIRED_VIEW,
                "evidence_required": True,
                "display_order": 1,
            },
        ),
        "audit": _insert_if_missing(
            session,
            Audit,
            CANONICAL_AUDIT_ID,
            {
                "audit_id": CANONICAL_AUDIT_ID,
                "company_id": CANONICAL_COMPANY_ID,
                "outlet_id": CANONICAL_OUTLET_ID,
                "checklist_id": CANONICAL_CHECKLIST_ID,
                "checklist_version": CANONICAL_CHECKLIST_VERSION,
                "assigned_auditor_user_id": CANONICAL_AUDITOR_USER_ID,
                "assigned_auditor_display_name": CANONICAL_AUDITOR_DISPLAY_NAME,
                "status": CANONICAL_AUDIT_STATUS,
                "due_at": CANONICAL_AUDIT_DUE_AT,
            },
        ),
        "audit_rule": _insert_if_missing(
            session,
            AuditRule,
            (CANONICAL_AUDIT_ID, CANONICAL_RULE_ID),
            {
                "audit_id": CANONICAL_AUDIT_ID,
                "rule_id": CANONICAL_RULE_ID,
                "checklist_id": CANONICAL_CHECKLIST_ID,
                "checklist_version": CANONICAL_CHECKLIST_VERSION,
                "latest_evidence_id": None,
                "last_upload_sequence": 0,
            },
        ),
    }
    return created


def run_seed(settings: Settings | None = None) -> dict[str, bool]:
    """Run canonical Batch 1 seeding against the configured database."""
    resolved = settings or get_settings()
    engine = build_engine(resolved)
    try:
        session_factory = build_session_factory(engine)
        with session_scope(session_factory) as session:
            return seed_canonical_batch1(session)
    finally:
        engine.dispose()


def main() -> int:
    """CLI entrypoint for `python -m auditra.seed`."""
    created = run_seed()
    inserted_count = sum(1 for was_created in created.values() if was_created)
    print(
        f"Batch 1 canonical seed completed for audit '{CANONICAL_AUDIT_ID}' "
        f"({inserted_count} new records inserted, "
        f"{len(created) - inserted_count} existing records preserved)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
