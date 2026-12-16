"""Add Batch 2 authentication, management, durable jobs, review, and lifecycle schema.

Revision ID: 20261215_0003
Revises: 20261214_0002
Create Date: 2026-12-15 18:50:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "20261215_0003"
down_revision: Union[str, Sequence[str], None] = "20261214_0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Apply additive Batch 2 schema while preserving existing Batch 1 data."""
    op.create_table(
        "accounts",
        sa.Column("user_id", sa.String(length=64), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("full_name", sa.String(length=255), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.Column(
            "status",
            sa.String(length=32),
            server_default="pending_activation",
            nullable=False,
        ),
        sa.Column("password_hash", sa.String(length=255), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("disabled_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("role IN ('ADMIN', 'AUDITOR', 'DEALER')", name="ck_accounts_role"),
        sa.CheckConstraint(
            "status IN ('pending_activation', 'active', 'disabled')",
            name="ck_accounts_status",
        ),
        sa.CheckConstraint("email = lower(email)", name="ck_accounts_email_lowercase"),
        sa.PrimaryKeyConstraint("user_id"),
    )
    op.create_index("ix_accounts_email", "accounts", ["email"], unique=True)
    op.create_index("ix_accounts_role", "accounts", ["role"], unique=False)
    op.create_index("ix_accounts_status", "accounts", ["status"], unique=False)

    op.create_table(
        "auth_sessions",
        sa.Column("session_id", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.String(length=64), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("csrf_token_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "last_active_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("idle_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("absolute_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["accounts.user_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("session_id"),
        sa.UniqueConstraint("token_hash"),
    )
    op.create_index("ix_auth_sessions_user_id", "auth_sessions", ["user_id"], unique=False)
    op.create_index(
        "ix_auth_sessions_user_revoked",
        "auth_sessions",
        ["user_id", "revoked_at"],
        unique=False,
    )

    op.create_table(
        "activation_tokens",
        sa.Column("token_id", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.String(length=64), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["created_by"], ["accounts.user_id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["user_id"], ["accounts.user_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("token_id"),
        sa.UniqueConstraint("token_hash"),
    )
    op.create_index("ix_activation_tokens_user_id", "activation_tokens", ["user_id"], unique=False)

    op.create_table(
        "login_rate_limits",
        sa.Column("rate_key", sa.String(length=384), nullable=False),
        sa.Column("attempt_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "window_started_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("rate_key"),
    )

    op.create_table(
        "reference_images",
        sa.Column("reference_image_id", sa.String(length=64), nullable=False),
        sa.Column("storage_key", sa.String(length=255), nullable=False),
        sa.Column("media_type", sa.String(length=32), nullable=False),
        sa.Column("byte_size", sa.BigInteger(), nullable=False),
        sa.Column("sha256_hex", sa.String(length=64), nullable=False),
        sa.Column("uploaded_by", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("byte_size > 0", name="ck_reference_images_byte_size_positive"),
        sa.CheckConstraint(
            "media_type IN ('image/jpeg', 'image/png')",
            name="ck_reference_images_media_type",
        ),
        sa.ForeignKeyConstraint(["uploaded_by"], ["accounts.user_id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("reference_image_id"),
        sa.UniqueConstraint("storage_key"),
    )

    # Backfill migration-safe pending_activation account placeholders for any existing Batch 1 users
    # so foreign keys succeed cleanly without inventing passwords or active credentials.
    op.execute(
        sa.text(
            """
            INSERT INTO accounts (user_id, email, full_name, role, status, password_hash)
            SELECT DISTINCT
                o.assigned_dealer_user_id,
                lower(o.assigned_dealer_user_id) || '@migrated.voltra.invalid',
                CASE
                    WHEN o.assigned_dealer_user_id = 'usr_dealer_s17' THEN 'Sector 17 Dealer'
                    ELSE o.assigned_dealer_user_id
                END,
                'DEALER',
                'pending_activation',
                NULL
            FROM outlets o
            WHERE o.assigned_dealer_user_id IS NOT NULL
            ON CONFLICT (user_id) DO NOTHING
            """
        )
    )
    op.execute(
        sa.text(
            """
            INSERT INTO accounts (user_id, email, full_name, role, status, password_hash)
            SELECT DISTINCT
                a.assigned_auditor_user_id,
                lower(a.assigned_auditor_user_id) || '@migrated.voltra.invalid',
                MAX(a.assigned_auditor_display_name),
                'AUDITOR',
                'pending_activation',
                NULL
            FROM audits a
            GROUP BY a.assigned_auditor_user_id
            ON CONFLICT (user_id) DO NOTHING
            """
        )
    )

    # Extend outlets
    op.add_column("outlets", sa.Column("code", sa.String(length=64), nullable=True))
    op.add_column("outlets", sa.Column("region", sa.String(length=128), nullable=True))
    op.add_column(
        "outlets",
        sa.Column("status", sa.String(length=32), server_default="active", nullable=False),
    )
    op.add_column(
        "outlets",
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.execute(
        sa.text(
            """
            UPDATE outlets
            SET
                code = CASE
                    WHEN outlet_id = 'outlet_voltra_s17' THEN 'VOL-S17'
                    ELSE upper(outlet_id)
                END,
                region = CASE
                    WHEN outlet_id = 'outlet_voltra_s17' AND region IS NULL THEN 'North'
                    ELSE region
                END
            WHERE code IS NULL
            """
        )
    )
    op.alter_column("outlets", "code", existing_type=sa.String(length=64), nullable=False)
    op.alter_column(
        "outlets",
        "assigned_dealer_user_id",
        existing_type=sa.String(length=64),
        nullable=True,
    )
    op.create_unique_constraint("uq_outlets_code", "outlets", ["code"])
    op.create_check_constraint(
        "ck_outlets_status",
        "outlets",
        "status IN ('active', 'archived')",
    )
    op.create_check_constraint(
        "ck_outlets_code_uppercase",
        "outlets",
        "code = upper(code)",
    )
    op.create_foreign_key(
        "fk_outlets_assigned_dealer_user",
        "outlets",
        "accounts",
        ["assigned_dealer_user_id"],
        ["user_id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_outlets_status", "outlets", ["status"], unique=False)

    # Extend checklists
    op.add_column("checklists", sa.Column("title", sa.String(length=255), nullable=True))
    op.add_column("checklists", sa.Column("description", sa.Text(), nullable=True))
    op.add_column(
        "checklists",
        sa.Column("status", sa.String(length=32), server_default="draft", nullable=False),
    )
    op.add_column("checklists", sa.Column("published_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("checklists", sa.Column("created_by", sa.String(length=64), nullable=True))
    op.execute(
        sa.text(
            """
            UPDATE checklists
            SET
                title = CASE
                    WHEN checklist_id = 'chk_retail_compliance' THEN 'Retail Counter Compliance'
                    ELSE checklist_id
                END,
                status = 'published',
                published_at = COALESCE(published_at, created_at)
            WHERE title IS NULL
            """
        )
    )
    op.alter_column("checklists", "title", existing_type=sa.String(length=255), nullable=False)
    op.create_check_constraint(
        "ck_checklists_status",
        "checklists",
        "status IN ('draft', 'published')",
    )
    op.create_foreign_key(
        "fk_checklists_created_by",
        "checklists",
        "accounts",
        ["created_by"],
        ["user_id"],
        ondelete="SET NULL",
    )

    # Extend checklist_rules
    op.add_column(
        "checklist_rules",
        sa.Column(
            "category",
            sa.String(length=64),
            server_default="store_operations",
            nullable=False,
        ),
    )
    op.add_column(
        "checklist_rules",
        sa.Column("weight", sa.Integer(), server_default="1", nullable=False),
    )
    op.add_column(
        "checklist_rules",
        sa.Column("severity", sa.String(length=16), server_default="major", nullable=False),
    )
    op.add_column(
        "checklist_rules",
        sa.Column("na_eligible", sa.Boolean(), server_default="false", nullable=False),
    )
    op.add_column(
        "checklist_rules",
        sa.Column(
            "reference_image_required",
            sa.Boolean(),
            server_default="false",
            nullable=False,
        ),
    )
    op.add_column(
        "checklist_rules",
        sa.Column("reference_image_id", sa.String(length=64), nullable=True),
    )
    op.create_check_constraint(
        "ck_checklist_rules_weight_positive",
        "checklist_rules",
        "weight >= 1",
    )
    op.create_check_constraint(
        "ck_checklist_rules_severity",
        "checklist_rules",
        "severity IN ('critical', 'major', 'minor')",
    )
    op.create_foreign_key(
        "fk_checklist_rules_reference_image",
        "checklist_rules",
        "reference_images",
        ["reference_image_id"],
        ["reference_image_id"],
        ondelete="SET NULL",
    )

    # Extend audits
    op.add_column(
        "audits",
        sa.Column("active_retake_due_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "audits",
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "audits",
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column("audits", sa.Column("summary_note", sa.Text(), nullable=True))
    op.create_check_constraint(
        "ck_audits_status",
        "audits",
        "status IN ('assigned', 'in_progress', 'submitted', 'in_review', 'retake_requested', 'resubmitted', 'review_completed')",
    )
    op.create_foreign_key(
        "fk_audits_assigned_auditor_user",
        "audits",
        "accounts",
        ["assigned_auditor_user_id"],
        ["user_id"],
        ondelete="RESTRICT",
    )
    op.create_index("ix_audits_status", "audits", ["status"], unique=False)

    # Extend audit_rules with frozen rule snapshots
    op.add_column(
        "audit_rules",
        sa.Column("title_snapshot", sa.String(length=255), server_default="", nullable=False),
    )
    op.add_column(
        "audit_rules",
        sa.Column(
            "category_snapshot",
            sa.String(length=64),
            server_default="store_operations",
            nullable=False,
        ),
    )
    op.add_column(
        "audit_rules",
        sa.Column("criterion_snapshot", sa.Text(), server_default="", nullable=False),
    )
    op.add_column(
        "audit_rules",
        sa.Column("required_view_snapshot", sa.Text(), server_default="", nullable=False),
    )
    op.add_column(
        "audit_rules",
        sa.Column(
            "evidence_required_snapshot",
            sa.Boolean(),
            server_default="true",
            nullable=False,
        ),
    )
    op.add_column(
        "audit_rules",
        sa.Column("weight_snapshot", sa.Integer(), server_default="1", nullable=False),
    )
    op.add_column(
        "audit_rules",
        sa.Column(
            "severity_snapshot",
            sa.String(length=16),
            server_default="major",
            nullable=False,
        ),
    )
    op.add_column(
        "audit_rules",
        sa.Column(
            "na_eligible_snapshot",
            sa.Boolean(),
            server_default="false",
            nullable=False,
        ),
    )
    op.add_column(
        "audit_rules",
        sa.Column(
            "reference_image_required_snapshot",
            sa.Boolean(),
            server_default="false",
            nullable=False,
        ),
    )
    op.add_column(
        "audit_rules",
        sa.Column("reference_image_id_snapshot", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "audit_rules",
        sa.Column(
            "display_order_snapshot",
            sa.Integer(),
            server_default="1",
            nullable=False,
        ),
    )
    op.execute(
        sa.text(
            """
            UPDATE audit_rules ar
            SET
                title_snapshot = cr.title,
                category_snapshot = cr.category,
                criterion_snapshot = cr.criterion,
                required_view_snapshot = cr.required_view,
                evidence_required_snapshot = cr.evidence_required,
                weight_snapshot = cr.weight,
                severity_snapshot = cr.severity,
                na_eligible_snapshot = cr.na_eligible,
                reference_image_required_snapshot = cr.reference_image_required,
                reference_image_id_snapshot = cr.reference_image_id,
                display_order_snapshot = cr.display_order
            FROM checklist_rules cr
            WHERE ar.checklist_id = cr.checklist_id
              AND ar.checklist_version = cr.version
              AND ar.rule_id = cr.rule_id
            """
        )
    )
    op.create_check_constraint(
        "ck_audit_rules_weight_snapshot_positive",
        "audit_rules",
        "weight_snapshot >= 1",
    )
    op.create_check_constraint(
        "ck_audit_rules_severity_snapshot",
        "audit_rules",
        "severity_snapshot IN ('critical', 'major', 'minor')",
    )
    op.create_check_constraint(
        "ck_audit_rules_display_order_snapshot_positive",
        "audit_rules",
        "display_order_snapshot >= 1",
    )
    op.create_foreign_key(
        "fk_audit_rules_reference_image",
        "audit_rules",
        "reference_images",
        ["reference_image_id_snapshot"],
        ["reference_image_id"],
        ondelete="SET NULL",
    )

    # Extend evidence
    op.add_column("evidence", sa.Column("original_filename", sa.String(length=255), nullable=True))
    op.add_column(
        "evidence",
        sa.Column(
            "quality_warnings",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )
    op.create_unique_constraint(
        "uq_evidence_id_audit",
        "evidence",
        ["evidence_id", "audit_id"],
    )

    # Submissions, manifests, N/A requests, analysis_jobs
    op.create_table(
        "submissions",
        sa.Column("submission_id", sa.String(length=64), nullable=False),
        sa.Column("audit_id", sa.String(length=64), nullable=False),
        sa.Column("submission_version", sa.Integer(), nullable=False),
        sa.Column("submission_type", sa.String(length=16), server_default="initial", nullable=False),
        sa.Column("status", sa.String(length=16), server_default="draft", nullable=False),
        sa.Column(
            "rule_evidence_map",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("submitted_by", sa.String(length=64), nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("submission_version >= 1", name="ck_submissions_version_positive"),
        sa.CheckConstraint("submission_type IN ('initial', 'retake')", name="ck_submissions_type"),
        sa.CheckConstraint("status IN ('draft', 'submitted')", name="ck_submissions_status"),
        sa.ForeignKeyConstraint(["audit_id"], ["audits.audit_id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["submitted_by"], ["accounts.user_id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("submission_id"),
        sa.UniqueConstraint("audit_id", "idempotency_key", name="uq_submissions_audit_idempotency"),
        sa.UniqueConstraint("audit_id", "submission_version", name="uq_submissions_audit_version"),
        sa.UniqueConstraint("submission_id", "audit_id", name="uq_submissions_id_audit"),
    )
    op.create_index("ix_submissions_audit_id", "submissions", ["audit_id"], unique=False)

    op.create_table(
        "submission_evidence",
        sa.Column("submission_id", sa.String(length=64), nullable=False),
        sa.Column("rule_id", sa.String(length=64), nullable=False),
        sa.Column("evidence_id", sa.String(length=64), nullable=False),
        sa.Column("audit_id", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["audit_id", "rule_id"],
            ["audit_rules.audit_id", "audit_rules.rule_id"],
            name="fk_submission_evidence_audit_rule",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["evidence_id", "audit_id"],
            ["evidence.evidence_id", "evidence.audit_id"],
            name="fk_submission_evidence_evidence_audit",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["submission_id", "audit_id"],
            ["submissions.submission_id", "submissions.audit_id"],
            name="fk_submission_evidence_submission",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("submission_id", "rule_id", "evidence_id"),
    )
    op.create_index("ix_submission_evidence_audit_id", "submission_evidence", ["audit_id"], unique=False)

    op.create_table(
        "na_requests",
        sa.Column("na_request_id", sa.String(length=64), nullable=False),
        sa.Column("audit_id", sa.String(length=64), nullable=False),
        sa.Column("rule_id", sa.String(length=64), nullable=False),
        sa.Column("submission_id", sa.String(length=64), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="pending", nullable=False),
        sa.Column("requested_by", sa.String(length=64), nullable=False),
        sa.Column("decided_by", sa.String(length=64), nullable=True),
        sa.Column("decision_reason", sa.Text(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("status IN ('pending', 'accepted', 'rejected')", name="ck_na_requests_status"),
        sa.ForeignKeyConstraint(
            ["audit_id", "rule_id"],
            ["audit_rules.audit_id", "audit_rules.rule_id"],
            name="fk_na_requests_audit_rule",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["decided_by"], ["accounts.user_id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["requested_by"], ["accounts.user_id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["submission_id", "audit_id"],
            ["submissions.submission_id", "submissions.audit_id"],
            name="fk_na_requests_submission",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("na_request_id"),
        sa.UniqueConstraint("submission_id", "rule_id", name="uq_na_requests_submission_rule"),
    )
    op.create_index("ix_na_requests_audit_id", "na_requests", ["audit_id"], unique=False)

    op.create_table(
        "analysis_jobs",
        sa.Column("job_id", sa.String(length=64), nullable=False),
        sa.Column("submission_id", sa.String(length=64), nullable=False),
        sa.Column("submission_version", sa.Integer(), nullable=False),
        sa.Column("audit_id", sa.String(length=64), nullable=False),
        sa.Column("rule_id", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), server_default="pending", nullable=False),
        sa.Column("attempt_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("max_attempts", sa.Integer(), server_default="3", nullable=False),
        sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("claim_token", sa.String(length=64), nullable=True),
        sa.Column("processing_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("retryable", sa.Boolean(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('pending', 'processing', 'completed', 'provider_unavailable', 'failed')",
            name="ck_analysis_jobs_status",
        ),
        sa.CheckConstraint("attempt_count >= 0", name="ck_analysis_jobs_attempt_count_nonnegative"),
        sa.CheckConstraint("max_attempts >= 1", name="ck_analysis_jobs_max_attempts_positive"),
        sa.CheckConstraint("submission_version >= 1", name="ck_analysis_jobs_submission_version_positive"),
        sa.ForeignKeyConstraint(
            ["audit_id", "rule_id"],
            ["audit_rules.audit_id", "audit_rules.rule_id"],
            name="fk_analysis_jobs_audit_rule",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["submission_id", "audit_id"],
            ["submissions.submission_id", "submissions.audit_id"],
            name="fk_analysis_jobs_submission",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("job_id"),
        sa.UniqueConstraint("submission_id", "rule_id", name="uq_analysis_jobs_submission_rule"),
    )
    op.create_index("ix_analysis_jobs_audit_rule", "analysis_jobs", ["audit_id", "rule_id"], unique=False)
    op.create_index(
        "ix_analysis_jobs_poll",
        "analysis_jobs",
        ["status", "next_retry_at", "lease_expires_at"],
        unique=False,
    )

    # Extend analysis_findings
    op.alter_column(
        "analysis_findings",
        "evidence_id",
        existing_type=sa.String(length=64),
        nullable=True,
    )
    op.add_column("analysis_findings", sa.Column("job_id", sa.String(length=64), nullable=True))
    op.add_column("analysis_findings", sa.Column("submission_id", sa.String(length=64), nullable=True))
    op.add_column("analysis_findings", sa.Column("submission_version", sa.Integer(), nullable=True))
    op.add_column(
        "analysis_findings",
        sa.Column(
            "evidence_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )
    op.add_column(
        "analysis_findings",
        sa.Column(
            "bounding_regions",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )
    op.add_column(
        "analysis_findings",
        sa.Column(
            "quality_warnings",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )
    op.add_column("analysis_findings", sa.Column("model_name", sa.String(length=128), nullable=True))
    op.add_column("analysis_findings", sa.Column("prompt_version", sa.String(length=64), nullable=True))
    op.create_unique_constraint("uq_analysis_findings_job_id", "analysis_findings", ["job_id"])
    op.create_foreign_key(
        "fk_analysis_findings_job_id",
        "analysis_findings",
        "analysis_jobs",
        ["job_id"],
        ["job_id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_analysis_findings_submission_id",
        "analysis_findings",
        "submissions",
        ["submission_id"],
        ["submission_id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_findings_submission_rule",
        "analysis_findings",
        ["submission_id", "rule_id"],
        unique=False,
    )
    op.execute(
        sa.text(
            """
            UPDATE analysis_findings
            SET evidence_ids = jsonb_build_array(evidence_id)
            WHERE evidence_id IS NOT NULL AND evidence_ids = '[]'::jsonb
            """
        )
    )

    # Human review decisions, retake requests, audit events
    op.create_table(
        "human_review_decisions",
        sa.Column("decision_id", sa.String(length=64), nullable=False),
        sa.Column("audit_id", sa.String(length=64), nullable=False),
        sa.Column("rule_id", sa.String(length=64), nullable=False),
        sa.Column("submission_id", sa.String(length=64), nullable=False),
        sa.Column("submission_version", sa.Integer(), nullable=False),
        sa.Column("finding_id", sa.String(length=64), nullable=True),
        sa.Column("decision_type", sa.String(length=32), nullable=False),
        sa.Column("final_outcome", sa.String(length=32), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column(
            "linked_evidence_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("decided_by", sa.String(length=64), nullable=False),
        sa.Column(
            "decided_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("is_current", sa.Boolean(), server_default="true", nullable=False),
        sa.CheckConstraint(
            "decision_type IN ('confirm_ai', 'override_ai', 'manual_decision', 'accept_na', 'reject_na', 'request_retake')",
            name="ck_human_decisions_type",
        ),
        sa.CheckConstraint(
            "final_outcome IS NULL OR final_outcome IN ('pass', 'fail', 'not_applicable')",
            name="ck_human_decisions_outcome",
        ),
        sa.CheckConstraint(
            "submission_version >= 1",
            name="ck_human_decisions_submission_version_positive",
        ),
        sa.ForeignKeyConstraint(
            ["audit_id", "rule_id"],
            ["audit_rules.audit_id", "audit_rules.rule_id"],
            name="fk_human_decisions_audit_rule",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["decided_by"], ["accounts.user_id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["finding_id"], ["analysis_findings.finding_id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["submission_id", "audit_id"],
            ["submissions.submission_id", "submissions.audit_id"],
            name="fk_human_decisions_submission",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("decision_id"),
    )
    op.create_index(
        "ix_human_decisions_audit_rule",
        "human_review_decisions",
        ["audit_id", "rule_id"],
        unique=False,
    )
    op.create_index(
        "ux_human_decisions_current_rule",
        "human_review_decisions",
        ["audit_id", "rule_id"],
        unique=True,
        postgresql_where=sa.text("is_current = true"),
    )

    op.create_table(
        "retake_requests",
        sa.Column("retake_id", sa.String(length=64), nullable=False),
        sa.Column("audit_id", sa.String(length=64), nullable=False),
        sa.Column("rule_id", sa.String(length=64), nullable=False),
        sa.Column("submission_id", sa.String(length=64), nullable=False),
        sa.Column("requested_by", sa.String(length=64), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("retake_due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="open", nullable=False),
        sa.Column("resolved_submission_id", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("status IN ('open', 'resubmitted', 'resolved')", name="ck_retakes_status"),
        sa.ForeignKeyConstraint(
            ["audit_id", "rule_id"],
            ["audit_rules.audit_id", "audit_rules.rule_id"],
            name="fk_retakes_audit_rule",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["requested_by"], ["accounts.user_id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["resolved_submission_id"],
            ["submissions.submission_id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["submission_id", "audit_id"],
            ["submissions.submission_id", "submissions.audit_id"],
            name="fk_retakes_submission",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("retake_id"),
    )
    op.create_index(
        "ix_retakes_audit_rule_status",
        "retake_requests",
        ["audit_id", "rule_id", "status"],
        unique=False,
    )

    op.create_table(
        "audit_events",
        sa.Column("event_id", sa.String(length=64), nullable=False),
        sa.Column("audit_id", sa.String(length=64), nullable=False),
        sa.Column("actor_user_id", sa.String(length=64), nullable=True),
        sa.Column("actor_role", sa.String(length=32), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["actor_user_id"], ["accounts.user_id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["audit_id"], ["audits.audit_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("event_id"),
    )
    op.create_index(
        "ix_audit_events_audit_created",
        "audit_events",
        ["audit_id", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    """Revert Batch 2 schema additions back to Batch 1 revision 20261214_0002."""
    op.drop_index("ix_audit_events_audit_created", table_name="audit_events")
    op.drop_table("audit_events")

    op.drop_index("ix_retakes_audit_rule_status", table_name="retake_requests")
    op.drop_table("retake_requests")

    op.drop_index("ux_human_decisions_current_rule", table_name="human_review_decisions")
    op.drop_index("ix_human_decisions_audit_rule", table_name="human_review_decisions")
    op.drop_table("human_review_decisions")

    op.drop_index("ix_findings_submission_rule", table_name="analysis_findings")
    op.drop_constraint("fk_analysis_findings_submission_id", "analysis_findings", type_="foreignkey")
    op.drop_constraint("fk_analysis_findings_job_id", "analysis_findings", type_="foreignkey")
    op.drop_constraint("uq_analysis_findings_job_id", "analysis_findings", type_="unique")
    op.drop_column("analysis_findings", "prompt_version")
    op.drop_column("analysis_findings", "model_name")
    op.drop_column("analysis_findings", "quality_warnings")
    op.drop_column("analysis_findings", "bounding_regions")
    op.drop_column("analysis_findings", "evidence_ids")
    op.drop_column("analysis_findings", "submission_version")
    op.drop_column("analysis_findings", "submission_id")
    op.drop_column("analysis_findings", "job_id")
    op.execute(sa.text("DELETE FROM analysis_findings WHERE evidence_id IS NULL"))
    op.alter_column(
        "analysis_findings",
        "evidence_id",
        existing_type=sa.String(length=64),
        nullable=False,
    )

    op.drop_index("ix_analysis_jobs_poll", table_name="analysis_jobs")
    op.drop_index("ix_analysis_jobs_audit_rule", table_name="analysis_jobs")
    op.drop_table("analysis_jobs")

    op.drop_index("ix_na_requests_audit_id", table_name="na_requests")
    op.drop_table("na_requests")

    op.drop_index("ix_submission_evidence_audit_id", table_name="submission_evidence")
    op.drop_table("submission_evidence")

    op.drop_index("ix_submissions_audit_id", table_name="submissions")
    op.drop_table("submissions")

    op.drop_constraint("uq_evidence_id_audit", "evidence", type_="unique")
    op.drop_column("evidence", "quality_warnings")
    op.drop_column("evidence", "original_filename")

    op.drop_constraint("fk_audit_rules_reference_image", "audit_rules", type_="foreignkey")
    op.drop_constraint("ck_audit_rules_display_order_snapshot_positive", "audit_rules", type_="check")
    op.drop_constraint("ck_audit_rules_severity_snapshot", "audit_rules", type_="check")
    op.drop_constraint("ck_audit_rules_weight_snapshot_positive", "audit_rules", type_="check")
    op.drop_column("audit_rules", "display_order_snapshot")
    op.drop_column("audit_rules", "reference_image_id_snapshot")
    op.drop_column("audit_rules", "reference_image_required_snapshot")
    op.drop_column("audit_rules", "na_eligible_snapshot")
    op.drop_column("audit_rules", "severity_snapshot")
    op.drop_column("audit_rules", "weight_snapshot")
    op.drop_column("audit_rules", "evidence_required_snapshot")
    op.drop_column("audit_rules", "required_view_snapshot")
    op.drop_column("audit_rules", "criterion_snapshot")
    op.drop_column("audit_rules", "category_snapshot")
    op.drop_column("audit_rules", "title_snapshot")

    op.drop_index("ix_audits_status", table_name="audits")
    op.drop_constraint("fk_audits_assigned_auditor_user", "audits", type_="foreignkey")
    op.drop_constraint("ck_audits_status", "audits", type_="check")
    op.drop_column("audits", "summary_note")
    op.drop_column("audits", "reviewed_at")
    op.drop_column("audits", "submitted_at")
    op.drop_column("audits", "active_retake_due_at")

    op.drop_constraint("fk_checklist_rules_reference_image", "checklist_rules", type_="foreignkey")
    op.drop_constraint("ck_checklist_rules_severity", "checklist_rules", type_="check")
    op.drop_constraint("ck_checklist_rules_weight_positive", "checklist_rules", type_="check")
    op.drop_column("checklist_rules", "reference_image_id")
    op.drop_column("checklist_rules", "reference_image_required")
    op.drop_column("checklist_rules", "na_eligible")
    op.drop_column("checklist_rules", "severity")
    op.drop_column("checklist_rules", "weight")
    op.drop_column("checklist_rules", "category")

    op.drop_constraint("fk_checklists_created_by", "checklists", type_="foreignkey")
    op.drop_constraint("ck_checklists_status", "checklists", type_="check")
    op.drop_column("checklists", "created_by")
    op.drop_column("checklists", "published_at")
    op.drop_column("checklists", "status")
    op.drop_column("checklists", "description")
    op.drop_column("checklists", "title")

    op.drop_index("ix_outlets_status", table_name="outlets")
    op.drop_constraint("fk_outlets_assigned_dealer_user", "outlets", type_="foreignkey")
    op.drop_constraint("ck_outlets_code_uppercase", "outlets", type_="check")
    op.drop_constraint("ck_outlets_status", "outlets", type_="check")
    op.drop_constraint("uq_outlets_code", "outlets", type_="unique")
    op.execute(sa.text("UPDATE outlets SET assigned_dealer_user_id = 'usr_dealer_s17' WHERE assigned_dealer_user_id IS NULL"))
    op.alter_column(
        "outlets",
        "assigned_dealer_user_id",
        existing_type=sa.String(length=64),
        nullable=False,
    )
    op.drop_column("outlets", "updated_at")
    op.drop_column("outlets", "status")
    op.drop_column("outlets", "region")
    op.drop_column("outlets", "code")

    op.drop_table("reference_images")
    op.drop_table("login_rate_limits")
    op.drop_index("ix_activation_tokens_user_id", table_name="activation_tokens")
    op.drop_table("activation_tokens")
    op.drop_index("ix_auth_sessions_user_revoked", table_name="auth_sessions")
    op.drop_index("ix_auth_sessions_user_id", table_name="auth_sessions")
    op.drop_table("auth_sessions")
    op.drop_index("ix_accounts_status", table_name="accounts")
    op.drop_index("ix_accounts_role", table_name="accounts")
    op.drop_index("ix_accounts_email", table_name="accounts")
    op.drop_table("accounts")
