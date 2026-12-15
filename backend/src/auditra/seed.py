"""Idempotent canonical Batch 1 and Batch 2 seed commands for Auditra AI."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import literal
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from auditra.config import Settings, get_settings
from auditra.db import build_engine, build_session_factory, session_scope
from auditra.models import (
    Account,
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
CANONICAL_OUTLET_CODE = "VOL-S17"
CANONICAL_OUTLET_NAME = "Voltra Electronics - Sector 17 Flagship"
CANONICAL_OUTLET_CITY = "Chandigarh"
CANONICAL_OUTLET_REGION = "North"
CANONICAL_DEALER_USER_ID = "usr_dealer_s17"
CANONICAL_DEALER_EMAIL = "dealer.s17@voltra.example"
CANONICAL_DEALER_DISPLAY_NAME = "Neha Kapoor"

CANONICAL_CHECKLIST_ID = "chk_retail_compliance"
CANONICAL_CHECKLIST_VERSION = "1.0.0"
CANONICAL_CHECKLIST_TITLE = "Retail Counter Compliance"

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
CANONICAL_AUDITOR_EMAIL = "auditor.01@voltra.example"
CANONICAL_AUDITOR_DISPLAY_NAME = "Rohan Kulkarni"

B2_CHECKLIST_ID = "chk_electronics_dealer_v2"
B2_CHECKLIST_VERSION = "1.0.0"
B2_CHECKLIST_TITLE = "Electronics Dealership Compliance Inspection v2"
B2_CHECKLIST_DESCRIPTION = (
    "Multi-rule dealership audit checklist covering counter clearance, signage, "
    "product displays, promotional collateral, hygiene, and display comparison."
)

B2_OUTLET_ID = "outlet_voltra_s22"
B2_OUTLET_CODE = "VOL-S22"
B2_OUTLET_NAME = "Voltra Electronics - Sector 22 Hub"
B2_OUTLET_CITY = "Chandigarh"
B2_OUTLET_REGION = "North"

B2_DEMO_RULES: tuple[dict[str, object], ...] = (
    {
        "rule_id": "rule_counter_unobstructed",
        "title": "Counter Unobstructed",
        "category": "store_operations",
        "criterion": CANONICAL_RULE_CRITERION,
        "required_view": CANONICAL_RULE_REQUIRED_VIEW,
        "evidence_required": True,
        "weight": 5,
        "severity": "critical",
        "na_eligible": False,
        "reference_image_required": False,
        "reference_image_id": None,
        "display_order": 1,
    },
    {
        "rule_id": "rule_promo_signage_visible",
        "title": "Promotional Signage Visibility",
        "category": "brand_merchandising",
        "criterion": (
            "Authorized campaign header signage must be mounted cleanly, undamaged, "
            "unobstructed, and legible from the primary customer aisle."
        ),
        "required_view": (
            "Front-facing wide view of the main campaign header board and surrounding display frame."
        ),
        "evidence_required": True,
        "weight": 3,
        "severity": "major",
        "na_eligible": True,
        "reference_image_required": False,
        "reference_image_id": None,
        "display_order": 2,
    },
    {
        "rule_id": "rule_product_display_organized",
        "title": "Product Display Organization",
        "category": "merchandising_display",
        "criterion": (
            "Demo electronics units on the display table must stand upright, remain neatly "
            "spaced, and have routed security/power cords without tangles."
        ),
        "required_view": (
            "Full-length oblique view of the primary demo display table showing device alignment and cabling."
        ),
        "evidence_required": True,
        "weight": 4,
        "severity": "major",
        "na_eligible": False,
        "reference_image_required": False,
        "reference_image_id": None,
        "display_order": 3,
    },
    {
        "rule_id": "rule_promotional_material_present",
        "title": "Promotional Material Presence",
        "category": "brand_merchandising",
        "criterion": (
            "Current seasonal tent cards, specification stands, or printed brochures must "
            "be visibly placed in the designated promotional zone."
        ),
        "required_view": (
            "Medium-range photograph of the promotional collateral stand and adjacent product bay."
        ),
        "evidence_required": True,
        "weight": 2,
        "severity": "minor",
        "na_eligible": True,
        "reference_image_required": False,
        "reference_image_id": None,
        "display_order": 4,
    },
    {
        "rule_id": "rule_inspection_area_clean",
        "title": "Designated Inspection Area Cleanliness",
        "category": "store_hygiene",
        "criterion": (
            "Visible floor walkways, glass showcases, and service counter surfaces must be "
            "free of litter, spills, packaging scraps, and heavy dust buildup."
        ),
        "required_view": (
            "Well-lit wide view covering floor walkway, display glass, and counter surface."
        ),
        "evidence_required": True,
        "weight": 3,
        "severity": "major",
        "na_eligible": False,
        "reference_image_required": False,
        "reference_image_id": None,
        "display_order": 5,
    },
    {
        "rule_id": "rule_reference_display_match",
        "title": "Approved Reference Display Comparison",
        "category": "visual_merchandising",
        "criterion": (
            "Hero electronics bay arrangement, brand backdrop alignment, and shelf spacing "
            "must match the approved reference planogram."
        ),
        "required_view": (
            "Straight-on full elevation of the hero electronics bay matching the reference framing."
        ),
        "evidence_required": True,
        "weight": 5,
        "severity": "critical",
        "na_eligible": False,
        "reference_image_required": False,
        "reference_image_id": None,
        "display_order": 6,
    },
)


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

    Creates non-privileged `pending_activation` account placeholders for the
    canonical dealer and auditor without setting default passwords, and never
    overwrites existing operational records (`latest_evidence_id`, evidence,
    findings, or activated accounts).
    """
    _insert_if_missing(
        session,
        Account,
        CANONICAL_DEALER_USER_ID,
        {
            "user_id": CANONICAL_DEALER_USER_ID,
            "email": CANONICAL_DEALER_EMAIL,
            "full_name": CANONICAL_DEALER_DISPLAY_NAME,
            "role": "DEALER",
            "status": "pending_activation",
            "password_hash": None,
        },
    )
    _insert_if_missing(
        session,
        Account,
        CANONICAL_AUDITOR_USER_ID,
        {
            "user_id": CANONICAL_AUDITOR_USER_ID,
            "email": CANONICAL_AUDITOR_EMAIL,
            "full_name": CANONICAL_AUDITOR_DISPLAY_NAME,
            "role": "AUDITOR",
            "status": "pending_activation",
            "password_hash": None,
        },
    )

    published_at = datetime(2026, 12, 14, 9, 0, 0, tzinfo=timezone.utc)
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
                "code": CANONICAL_OUTLET_CODE,
                "name": CANONICAL_OUTLET_NAME,
                "city": CANONICAL_OUTLET_CITY,
                "region": CANONICAL_OUTLET_REGION,
                "status": "active",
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
                "title": CANONICAL_CHECKLIST_TITLE,
                "description": "Batch 1 single-rule retail counter compliance checklist.",
                "status": "published",
                "published_at": published_at,
                "created_by": None,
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
                "category": "store_operations",
                "criterion": CANONICAL_RULE_CRITERION,
                "required_view": CANONICAL_RULE_REQUIRED_VIEW,
                "evidence_required": True,
                "weight": 5,
                "severity": "critical",
                "na_eligible": False,
                "reference_image_required": False,
                "reference_image_id": None,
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
                "title_snapshot": CANONICAL_RULE_TITLE,
                "category_snapshot": "store_operations",
                "criterion_snapshot": CANONICAL_RULE_CRITERION,
                "required_view_snapshot": CANONICAL_RULE_REQUIRED_VIEW,
                "evidence_required_snapshot": True,
                "weight_snapshot": 5,
                "severity_snapshot": "critical",
                "na_eligible_snapshot": False,
                "reference_image_required_snapshot": False,
                "reference_image_id_snapshot": None,
                "display_order_snapshot": 1,
                "latest_evidence_id": None,
                "last_upload_sequence": 0,
            },
        ),
    }
    return created


def seed_canonical_batch2(session: Session) -> dict[str, bool]:
    """Idempotently insert Batch 2 fictional demo outlets and electronics checklist."""
    published_at = datetime(2026, 12, 14, 11, 0, 0, tzinfo=timezone.utc)
    created: dict[str, bool] = {}

    created["b2_outlet"] = _insert_if_missing(
        session,
        Outlet,
        B2_OUTLET_ID,
        {
            "outlet_id": B2_OUTLET_ID,
            "company_id": CANONICAL_COMPANY_ID,
            "code": B2_OUTLET_CODE,
            "name": B2_OUTLET_NAME,
            "city": B2_OUTLET_CITY,
            "region": B2_OUTLET_REGION,
            "status": "active",
            "assigned_dealer_user_id": None,
        },
    )
    created["b2_checklist"] = _insert_if_missing(
        session,
        Checklist,
        (B2_CHECKLIST_ID, B2_CHECKLIST_VERSION),
        {
            "checklist_id": B2_CHECKLIST_ID,
            "version": B2_CHECKLIST_VERSION,
            "title": B2_CHECKLIST_TITLE,
            "description": B2_CHECKLIST_DESCRIPTION,
            "status": "published",
            "published_at": published_at,
            "created_by": None,
        },
    )
    for rule_def in B2_DEMO_RULES:
        rule_id = str(rule_def["rule_id"])
        created[f"b2_rule:{rule_id}"] = _insert_if_missing(
            session,
            ChecklistRule,
            (B2_CHECKLIST_ID, B2_CHECKLIST_VERSION, rule_id),
            {
                "checklist_id": B2_CHECKLIST_ID,
                "version": B2_CHECKLIST_VERSION,
                **rule_def,
            },
        )
    return created


def run_seed(settings: Settings | None = None) -> dict[str, bool]:
    """Run canonical Batch 1 and Batch 2 seeding against the configured database."""
    resolved = settings or get_settings()
    engine = build_engine(resolved)
    try:
        session_factory = build_session_factory(engine)
        with session_scope(session_factory) as session:
            b1_created = seed_canonical_batch1(session)
            b2_created = seed_canonical_batch2(session)
            return {**b1_created, **b2_created}
    finally:
        engine.dispose()


def main() -> int:
    """CLI entrypoint for `python -m auditra.seed`."""
    created = run_seed()
    inserted_count = sum(1 for was_created in created.values() if was_created)
    print(
        f"Canonical seed completed for audit '{CANONICAL_AUDIT_ID}' and checklist '{B2_CHECKLIST_ID}' "
        f"({inserted_count} new records inserted, "
        f"{len(created) - inserted_count} existing records preserved)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
