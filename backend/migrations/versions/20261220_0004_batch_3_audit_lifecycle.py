"""Batch 3 additive dealership audit lifecycle, hierarchy, staged uploads, privacy, scoring, corrections, notifications, reports, and idempotency schema.

Revision ID: 20261220_0004
Revises: 20261215_0003
Create Date: 2026-12-20 12:00:00+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "20261220_0004"
down_revision: str | None = "20261215_0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply additive Batch 3 schema while preserving all Batch 1 and Batch 2 records."""
    # 1. Checklist hierarchy tables
    op.create_table(
        "checklist_groups",
        sa.Column("group_id", sa.String(length=64), nullable=False),
        sa.Column("checklist_id", sa.String(length=64), nullable=False),
        sa.Column("checklist_version", sa.String(length=32), nullable=False),
        sa.Column("source_group_id", sa.String(length=64), nullable=True),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("display_order", sa.Integer(), server_default="1", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["checklist_id", "checklist_version"],
            ["checklists.checklist_id", "checklists.version"],
            name="fk_checklist_groups_checklist",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("group_id", "checklist_id", "checklist_version"),
        sa.UniqueConstraint("checklist_id", "checklist_version", "group_id", name="uq_checklist_groups_key"),
        sa.CheckConstraint("display_order >= 1", name="ck_checklist_groups_order_positive"),
    )

    op.create_table(
        "focus_areas",
        sa.Column("focus_area_id", sa.String(length=64), nullable=False),
        sa.Column("checklist_id", sa.String(length=64), nullable=False),
        sa.Column("checklist_version", sa.String(length=32), nullable=False),
        sa.Column("group_id", sa.String(length=64), nullable=False),
        sa.Column("source_focus_id", sa.String(length=64), nullable=True),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("display_order", sa.Integer(), server_default="1", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["checklist_id", "checklist_version", "group_id"],
            ["checklist_groups.checklist_id", "checklist_groups.checklist_version", "checklist_groups.group_id"],
            name="fk_focus_areas_group",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("focus_area_id", "checklist_id", "checklist_version"),
        sa.UniqueConstraint("checklist_id", "checklist_version", "focus_area_id", name="uq_focus_areas_key"),
        sa.CheckConstraint("display_order >= 1", name="ck_focus_areas_order_positive"),
    )

    op.create_table(
        "required_view_slots",
        sa.Column("view_slot_id", sa.String(length=64), nullable=False),
        sa.Column("checklist_id", sa.String(length=64), nullable=False),
        sa.Column("checklist_version", sa.String(length=32), nullable=False),
        sa.Column("rule_id", sa.String(length=64), nullable=False),
        sa.Column("slot_label", sa.String(length=255), nullable=False),
        sa.Column("required_count", sa.Integer(), server_default="1", nullable=False),
        sa.Column("display_order", sa.Integer(), server_default="1", nullable=False),
        sa.Column("reuse_group", sa.String(length=64), nullable=True),
        sa.ForeignKeyConstraint(
            ["checklist_id", "checklist_version", "rule_id"],
            ["checklist_rules.checklist_id", "checklist_rules.version", "checklist_rules.rule_id"],
            name="fk_view_slots_checklist_rule",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("view_slot_id"),
        sa.UniqueConstraint("view_slot_id", "checklist_id", "checklist_version", name="uq_view_slots_id_checklist"),
        sa.CheckConstraint("required_count >= 1", name="ck_view_slots_required_count_positive"),
        sa.CheckConstraint("display_order >= 1", name="ck_view_slots_order_positive"),
    )

    # 2. Additive columns & constraints on existing checklists, checklist_rules, audits, audit_rules, submissions
    op.add_column("checklists", sa.Column("source_kind", sa.String(length=32), server_default="manual", nullable=False))
    op.add_column("checklists", sa.Column("source_fingerprint", sa.String(length=64), nullable=True))
    op.add_column("checklists", sa.Column("revision", sa.Integer(), server_default="1", nullable=False))
    op.create_check_constraint("ck_checklists_source_kind", "checklists", "source_kind IN ('manual', 'imported', 'cloned')")
    op.create_check_constraint("ck_checklists_revision_positive", "checklists", "revision >= 1")

    op.add_column("checklist_rules", sa.Column("focus_area_id", sa.String(length=64), nullable=True))
    op.add_column("checklist_rules", sa.Column("source_group_id", sa.String(length=64), nullable=True))
    op.add_column("checklist_rules", sa.Column("source_focus_id", sa.String(length=64), nullable=True))
    op.add_column("checklist_rules", sa.Column("source_question_id", sa.String(length=64), nullable=True))
    op.add_column("checklist_rules", sa.Column("stable_key", sa.String(length=128), nullable=True))
    op.add_column("checklist_rules", sa.Column("verification_mode", sa.String(length=24), server_default="visual_only", nullable=False))
    op.add_column("checklist_rules", sa.Column("coverage_rule", sa.String(length=32), server_default="all_required_views", nullable=False))
    op.add_column("checklist_rules", sa.Column("subject_linkage", sa.String(length=128), nullable=True))
    op.add_column("checklist_rules", sa.Column("retake_guidance", sa.Text(), nullable=True))
    op.add_column("checklist_rules", sa.Column("answer_type_status", sa.String(length=24), server_default="confirmed", nullable=False))
    op.add_column(
        "checklist_rules",
        sa.Column(
            "allowed_evidence_types",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("""'["image/jpeg", "image/png"]'::jsonb"""),
            nullable=False,
        ),
    )
    op.add_column("checklist_rules", sa.Column("reference_approved_by", sa.String(length=64), nullable=True))
    op.add_column("checklist_rules", sa.Column("reference_approved_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("checklist_rules", sa.Column("rule_fingerprint", sa.String(length=64), nullable=True))
    op.create_foreign_key(
        "fk_checklist_rules_focus_area",
        "checklist_rules",
        "focus_areas",
        ["checklist_id", "version", "focus_area_id"],
        ["checklist_id", "checklist_version", "focus_area_id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_checklist_rules_ref_approved_by",
        "checklist_rules",
        "accounts",
        ["reference_approved_by"],
        ["user_id"],
        ondelete="SET NULL",
    )
    op.create_check_constraint(
        "ck_checklist_rules_verification_mode",
        "checklist_rules",
        "verification_mode IN ('visual_only', 'mixed', 'manual_only')",
    )
    op.create_check_constraint(
        "ck_checklist_rules_answer_type_status",
        "checklist_rules",
        "answer_type_status IN ('confirmed', 'needs_human_confirmation')",
    )

    op.drop_constraint("ck_audits_status", "audits", type_="check")
    op.create_check_constraint(
        "ck_audits_status",
        "audits",
        "status IN ('assigned', 'in_progress', 'submitted', 'in_review', 'retake_requested', 'resubmitted', 'review_completed', 'correction_open', 'closed', 'superseded')",
    )
    op.create_unique_constraint("uq_audits_audit_company", "audits", ["audit_id", "company_id"])
    op.add_column("audits", sa.Column("lifecycle_version", sa.String(length=8), server_default="v2", nullable=False))
    op.add_column("audits", sa.Column("revision", sa.Integer(), server_default="1", nullable=False))
    op.add_column("audits", sa.Column("superseded_by_audit_id", sa.String(length=64), nullable=True))
    op.add_column("audits", sa.Column("supersedes_audit_id", sa.String(length=64), nullable=True))
    op.add_column("audits", sa.Column("supersede_reason", sa.Text(), nullable=True))
    op.add_column("audits", sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("audits", sa.Column("unscorable_at", sa.DateTime(timezone=True), nullable=True))
    op.create_foreign_key(
        "fk_audits_superseded_by", "audits", "audits", ["superseded_by_audit_id"], ["audit_id"], ondelete="SET NULL"
    )
    op.create_foreign_key(
        "fk_audits_supersedes", "audits", "audits", ["supersedes_audit_id"], ["audit_id"], ondelete="SET NULL"
    )
    op.create_check_constraint("ck_audits_lifecycle_version", "audits", "lifecycle_version IN ('v2', 'v3')")
    op.create_check_constraint("ck_audits_revision_positive", "audits", "revision >= 1")

    op.add_column("audit_rules", sa.Column("focus_area_title_snapshot", sa.String(length=255), nullable=True))
    op.add_column("audit_rules", sa.Column("source_question_id_snapshot", sa.String(length=64), nullable=True))
    op.add_column("audit_rules", sa.Column("verification_mode_snapshot", sa.String(length=24), server_default="visual_only", nullable=False))
    op.add_column("audit_rules", sa.Column("reference_sha256_snapshot", sa.String(length=64), nullable=True))
    op.add_column("audit_rules", sa.Column("rule_fingerprint", sa.String(length=64), server_default="", nullable=False))
    op.add_column(
        "audit_rules",
        sa.Column("suppressed_region_ids", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
    )
    op.create_check_constraint(
        "ck_audit_rules_verification_mode_snapshot",
        "audit_rules",
        "verification_mode_snapshot IN ('visual_only', 'mixed', 'manual_only')",
    )

    op.add_column("submissions", sa.Column("revision", sa.Integer(), server_default="1", nullable=False))
    op.create_check_constraint("ck_submissions_revision_positive", "submissions", "revision >= 1")

    # 3. Upload batches, intents, evidence extensions, links, reuse candidates
    op.create_table(
        "upload_batches",
        sa.Column("batch_id", sa.String(length=64), nullable=False),
        sa.Column("audit_id", sa.String(length=64), nullable=False),
        sa.Column("submission_id", sa.String(length=64), nullable=False),
        sa.Column("submission_type", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="open", nullable=False),
        sa.Column("revision", sa.Integer(), server_default="1", nullable=False),
        sa.Column("max_images", sa.Integer(), server_default="20", nullable=False),
        sa.Column("created_by", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("sealed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["audit_id"], ["audits.audit_id"], name="fk_upload_batches_audit", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["submission_id", "audit_id"],
            ["submissions.submission_id", "submissions.audit_id"],
            name="fk_upload_batches_submission",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["created_by"], ["accounts.user_id"], name="fk_upload_batches_user", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("batch_id"),
        sa.UniqueConstraint("batch_id", "audit_id", name="uq_upload_batches_id_audit"),
        sa.CheckConstraint("submission_type IN ('initial', 'retake')", name="ck_upload_batches_type"),
        sa.CheckConstraint("status IN ('open', 'sealed', 'expired')", name="ck_upload_batches_status"),
        sa.CheckConstraint("revision >= 1", name="ck_upload_batches_revision_positive"),
        sa.CheckConstraint("max_images = 20", name="ck_upload_batches_max_20"),
    )
    op.create_index("ix_upload_batches_audit_id", "upload_batches", ["audit_id"], unique=False)

    op.create_table(
        "upload_intents",
        sa.Column("intent_id", sa.String(length=64), nullable=False),
        sa.Column("batch_id", sa.String(length=64), nullable=False),
        sa.Column("audit_id", sa.String(length=64), nullable=False),
        sa.Column("rule_id", sa.String(length=64), nullable=False),
        sa.Column("view_slot_id", sa.String(length=64), nullable=True),
        sa.Column("company_id", sa.String(length=64), nullable=False),
        sa.Column("uploaded_by", sa.String(length=64), nullable=False),
        sa.Column("upload_mode", sa.String(length=24), nullable=False),
        sa.Column("declared_media_type", sa.String(length=32), nullable=False),
        sa.Column("declared_byte_size", sa.BigInteger(), nullable=False),
        sa.Column("declared_sha256_hex", sa.String(length=64), nullable=False),
        sa.Column("staging_storage_key", sa.String(length=255), nullable=True),
        sa.Column("status", sa.String(length=16), server_default="issued", nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("supersedes_intent_id", sa.String(length=64), nullable=True),
        sa.Column("finalized_evidence_id", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["batch_id", "audit_id"],
            ["upload_batches.batch_id", "upload_batches.audit_id"],
            name="fk_upload_intents_batch",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["audit_id", "rule_id"],
            ["audit_rules.audit_id", "audit_rules.rule_id"],
            name="fk_upload_intents_audit_rule",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["audit_id", "company_id"],
            ["audits.audit_id", "audits.company_id"],
            name="fk_upload_intents_audit_company",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["view_slot_id"], ["required_view_slots.view_slot_id"], name="fk_upload_intents_slot", ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["uploaded_by"], ["accounts.user_id"], name="fk_upload_intents_user", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["supersedes_intent_id"], ["upload_intents.intent_id"], name="fk_upload_intents_supersedes", ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["finalized_evidence_id"], ["evidence.evidence_id"], name="fk_upload_intents_evidence", ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("intent_id"),
        sa.UniqueConstraint("staging_storage_key"),
        sa.UniqueConstraint("finalized_evidence_id"),
        sa.CheckConstraint("upload_mode IN ('direct_put', 'local_multipart')", name="ck_upload_intents_mode"),
        sa.CheckConstraint("declared_media_type IN ('image/jpeg', 'image/png')", name="ck_upload_intents_media_type"),
        sa.CheckConstraint("declared_byte_size >= 1 AND declared_byte_size <= 10485760", name="ck_upload_intents_byte_size"),
        sa.CheckConstraint("status IN ('issued', 'finalized', 'expired', 'failed')", name="ck_upload_intents_status"),
    )
    op.create_index("ix_upload_intents_batch_id", "upload_intents", ["batch_id"], unique=False)
    op.create_index("ix_upload_intents_status_expires", "upload_intents", ["status", "expires_at"], unique=False)
    op.create_index(
        "ux_upload_intents_supersedes",
        "upload_intents",
        ["supersedes_intent_id"],
        unique=True,
        postgresql_where=sa.text("supersedes_intent_id IS NOT NULL AND status IN ('issued', 'finalized')"),
    )

    op.add_column("evidence", sa.Column("evidence_purpose", sa.String(length=24), server_default="submission", nullable=False))
    op.add_column("evidence", sa.Column("batch_id", sa.String(length=64), nullable=True))
    op.add_column("evidence", sa.Column("intent_id", sa.String(length=64), nullable=True))
    op.add_column("evidence", sa.Column("perceptual_hash_hex", sa.String(length=16), nullable=True))
    op.add_column("evidence", sa.Column("exif_orientation", sa.Integer(), nullable=True))
    op.add_column("evidence", sa.Column("width", sa.Integer(), nullable=True))
    op.add_column("evidence", sa.Column("height", sa.Integer(), nullable=True))
    op.add_column("evidence", sa.Column("derived_privacy_key", sa.String(length=255), nullable=True))
    op.add_column("evidence", sa.Column("privacy_redacted_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("evidence", sa.Column("training_excluded", sa.Boolean(), server_default="false", nullable=False))
    op.create_check_constraint("ck_evidence_purpose", "evidence", "evidence_purpose IN ('submission', 'correction_proof')")
    op.create_foreign_key("fk_evidence_batch", "evidence", "upload_batches", ["batch_id"], ["batch_id"], ondelete="SET NULL")
    op.create_foreign_key("fk_evidence_intent", "evidence", "upload_intents", ["intent_id"], ["intent_id"], ondelete="SET NULL")

    op.create_table(
        "submission_evidence_links",
        sa.Column("link_id", sa.String(length=64), nullable=False),
        sa.Column("submission_id", sa.String(length=64), nullable=False),
        sa.Column("audit_id", sa.String(length=64), nullable=False),
        sa.Column("rule_id", sa.String(length=64), nullable=False),
        sa.Column("view_slot_id", sa.String(length=64), nullable=False),
        sa.Column("evidence_id", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["submission_id", "audit_id"],
            ["submissions.submission_id", "submissions.audit_id"],
            name="fk_sub_ev_links_submission",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["audit_id", "rule_id"],
            ["audit_rules.audit_id", "audit_rules.rule_id"],
            name="fk_sub_ev_links_audit_rule",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["evidence_id", "audit_id"],
            ["evidence.evidence_id", "evidence.audit_id"],
            name="fk_sub_ev_links_evidence_audit",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["view_slot_id"], ["required_view_slots.view_slot_id"], name="fk_sub_ev_links_slot", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("link_id"),
        sa.UniqueConstraint("submission_id", "rule_id", "view_slot_id", "evidence_id", name="uq_sub_ev_links_slot"),
    )
    op.create_index("ix_submission_evidence_links_submission_id", "submission_evidence_links", ["submission_id"], unique=False)
    op.create_index("ix_submission_evidence_links_audit_id", "submission_evidence_links", ["audit_id"], unique=False)

    op.create_table(
        "reuse_candidates",
        sa.Column("candidate_id", sa.String(length=64), nullable=False),
        sa.Column("audit_id", sa.String(length=64), nullable=False),
        sa.Column("rule_id", sa.String(length=64), nullable=False),
        sa.Column("evidence_id", sa.String(length=64), nullable=False),
        sa.Column("matched_evidence_id", sa.String(length=64), nullable=False),
        sa.Column("same_outlet", sa.Boolean(), nullable=False),
        sa.Column("method", sa.String(length=16), nullable=False),
        sa.Column("hamming_distance", sa.Integer(), nullable=False),
        sa.Column("disposition", sa.String(length=36), server_default="pending_review", nullable=False),
        sa.Column("reviewed_by", sa.String(length=64), nullable=True),
        sa.Column("disposition_note", sa.Text(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["audit_id", "rule_id"],
            ["audit_rules.audit_id", "audit_rules.rule_id"],
            name="fk_reuse_candidates_audit_rule",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["evidence_id", "audit_id"],
            ["evidence.evidence_id", "evidence.audit_id"],
            name="fk_reuse_candidates_evidence_audit",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["matched_evidence_id"], ["evidence.evidence_id"], name="fk_reuse_candidates_matched", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["reviewed_by"], ["accounts.user_id"], name="fk_reuse_candidates_reviewer", ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("candidate_id"),
        sa.UniqueConstraint("audit_id", "rule_id", "evidence_id", "matched_evidence_id", name="uq_reuse_candidates_pair"),
        sa.CheckConstraint("method IN ('sha256', 'dhash_64')", name="ck_reuse_candidates_method"),
        sa.CheckConstraint("hamming_distance >= 0", name="ck_reuse_candidates_distance_nonnegative"),
        sa.CheckConstraint(
            "disposition IN ('pending_review', 'valid_shared_view', 'valid_coincidental_similarity', 'flag_reused_invalid')",
            name="ck_reuse_candidates_disposition",
        ),
    )
    op.create_index("ix_reuse_candidates_audit_id", "reuse_candidates", ["audit_id"], unique=False)

    # 4. Privacy consents, derivations, training exclusions
    op.create_table(
        "privacy_consents",
        sa.Column("consent_id", sa.String(length=64), nullable=False),
        sa.Column("audit_id", sa.String(length=64), nullable=False),
        sa.Column("company_id", sa.String(length=64), nullable=False),
        sa.Column("granted_by", sa.String(length=64), nullable=False),
        sa.Column("external_processing_consented", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("retention_policy_acknowledged", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("withdrawn_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("training_export_permitted", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["audit_id", "company_id"],
            ["audits.audit_id", "audits.company_id"],
            name="fk_privacy_consents_audit_company",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["granted_by"], ["accounts.user_id"], name="fk_privacy_consents_user", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("consent_id"),
    )
    op.create_index("ix_privacy_consents_audit_id", "privacy_consents", ["audit_id"], unique=False)

    op.create_table(
        "evidence_derivations",
        sa.Column("derivation_id", sa.String(length=64), nullable=False),
        sa.Column("evidence_id", sa.String(length=64), nullable=True),
        sa.Column("reference_image_id", sa.String(length=64), nullable=True),
        sa.Column("storage_key", sa.String(length=255), nullable=True),
        sa.Column("sha256_hex", sa.String(length=64), nullable=True),
        sa.Column("exif_stripped", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("normalized_orientation", sa.Integer(), nullable=True),
        sa.Column(
            "masked_regions",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("privacy_disposition", sa.String(length=48), nullable=False),
        sa.Column("manual_fallback_triggered", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("fallback_reason", sa.Text(), nullable=True),
        sa.Column("consent_id", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["evidence_id"], ["evidence.evidence_id"], name="fk_derivations_evidence", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["reference_image_id"], ["reference_images.reference_image_id"], name="fk_derivations_ref", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["consent_id"], ["privacy_consents.consent_id"], name="fk_derivations_consent", ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("derivation_id"),
        sa.UniqueConstraint("storage_key"),
        sa.CheckConstraint(
            "privacy_disposition IN ('cleared', 'blocked_consent_absent', 'blocked_consent_withdrawn', 'blocked_uncertain_masking', 'blocked_insufficient_clearance')",
            name="ck_evidence_derivations_disposition",
        ),
    )
    op.create_index("ix_evidence_derivations_evidence_id", "evidence_derivations", ["evidence_id"], unique=False)

    op.create_table(
        "training_export_exclusions",
        sa.Column("exclusion_id", sa.String(length=64), nullable=False),
        sa.Column("scope_type", sa.String(length=24), nullable=False),
        sa.Column("scope_id", sa.String(length=64), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("excluded_by", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["excluded_by"], ["accounts.user_id"], name="fk_training_exclusions_user", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("exclusion_id"),
        sa.UniqueConstraint("scope_type", "scope_id", name="uq_training_exclusions_scope_id"),
        sa.CheckConstraint("scope_type IN ('company', 'outlet', 'audit', 'evidence')", name="ck_training_exclusions_scope"),
    )

    # 5. Baselines, corrective tasks, proofs, decisions
    op.create_table(
        "audit_baselines",
        sa.Column("baseline_id", sa.String(length=64), nullable=False),
        sa.Column("audit_id", sa.String(length=64), nullable=False),
        sa.Column("company_id", sa.String(length=64), nullable=False),
        sa.Column("outlet_id", sa.String(length=64), nullable=False),
        sa.Column("approved_by", sa.String(length=64), nullable=False),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("audit_revision", sa.Integer(), nullable=False),
        sa.Column("total_scorable_weight_t", sa.Integer(), nullable=False),
        sa.Column("passed_weight_p", sa.Integer(), nullable=False),
        sa.Column("failed_weight_f", sa.Integer(), nullable=False),
        sa.Column("exempt_weight", sa.Integer(), nullable=False),
        sa.Column("coverage_numerator", sa.Integer(), nullable=False),
        sa.Column("original_score_num", sa.Integer(), nullable=False),
        sa.Column("original_score_den", sa.Integer(), nullable=False),
        sa.Column("original_score_display", sa.String(length=10), nullable=False),
        sa.Column("original_grade", sa.String(length=32), nullable=False),
        sa.Column("unresolved_critical_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("summary_note", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["audit_id"], ["audits.audit_id"], name="fk_audit_baselines_audit", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["audit_id", "company_id"], ["audits.audit_id", "audits.company_id"], name="fk_audit_baselines_audit_company", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["outlet_id"], ["outlets.outlet_id"], name="fk_audit_baselines_outlet", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["approved_by"], ["accounts.user_id"], name="fk_audit_baselines_user", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("baseline_id"),
        sa.UniqueConstraint("audit_id", name="uq_audit_baselines_audit_id"),
        sa.CheckConstraint("total_scorable_weight_t >= 1", name="ck_audit_baselines_t_positive"),
        sa.CheckConstraint("passed_weight_p >= 0", name="ck_audit_baselines_p_nonneg"),
        sa.CheckConstraint("failed_weight_f >= 0", name="ck_audit_baselines_f_nonneg"),
        sa.CheckConstraint("exempt_weight >= 0", name="ck_audit_baselines_exempt_nonneg"),
        sa.CheckConstraint("original_score_den >= 1", name="ck_audit_baselines_den_positive"),
        sa.CheckConstraint("unresolved_critical_count >= 0", name="ck_audit_baselines_crit_nonneg"),
    )
    op.create_index("ix_audit_baselines_company_id", "audit_baselines", ["company_id"], unique=False)
    op.create_index("ix_audit_baselines_outlet_id", "audit_baselines", ["outlet_id"], unique=False)

    op.create_table(
        "audit_baseline_items",
        sa.Column("item_id", sa.String(length=64), nullable=False),
        sa.Column("baseline_id", sa.String(length=64), nullable=False),
        sa.Column("audit_id", sa.String(length=64), nullable=False),
        sa.Column("rule_id", sa.String(length=64), nullable=False),
        sa.Column("weight_snapshot", sa.Integer(), nullable=False),
        sa.Column("severity_snapshot", sa.String(length=16), nullable=False),
        sa.Column("rule_fingerprint", sa.String(length=64), server_default="", nullable=False),
        sa.Column("final_outcome", sa.String(length=24), nullable=False),
        sa.Column("is_repeat_failure", sa.Boolean(), server_default="false", nullable=False),
        sa.ForeignKeyConstraint(["baseline_id"], ["audit_baselines.baseline_id"], name="fk_baseline_items_baseline", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["audit_id", "rule_id"], ["audit_rules.audit_id", "audit_rules.rule_id"], name="fk_baseline_items_audit_rule", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("item_id"),
        sa.UniqueConstraint("baseline_id", "rule_id", name="uq_baseline_items_baseline_rule"),
        sa.CheckConstraint("weight_snapshot >= 1", name="ck_baseline_items_weight_positive"),
        sa.CheckConstraint("final_outcome IN ('pass', 'fail', 'not_applicable')", name="ck_baseline_items_outcome"),
    )
    op.create_index("ix_audit_baseline_items_baseline_id", "audit_baseline_items", ["baseline_id"], unique=False)

    op.create_table(
        "corrective_tasks",
        sa.Column("task_id", sa.String(length=64), nullable=False),
        sa.Column("audit_id", sa.String(length=64), nullable=False),
        sa.Column("baseline_id", sa.String(length=64), nullable=False),
        sa.Column("company_id", sa.String(length=64), nullable=False),
        sa.Column("outlet_id", sa.String(length=64), nullable=False),
        sa.Column("rule_id", sa.String(length=64), nullable=False),
        sa.Column("owner_user_id", sa.String(length=64), nullable=False),
        sa.Column("issued_by", sa.String(length=64), nullable=False),
        sa.Column("revision", sa.Integer(), server_default="1", nullable=False),
        sa.Column("status", sa.String(length=24), server_default="open", nullable=False),
        sa.Column("weight_snapshot", sa.Integer(), nullable=False),
        sa.Column("severity", sa.String(length=16), nullable=False),
        sa.Column("instruction", sa.Text(), nullable=False),
        sa.Column("proof_requirement", sa.Text(), nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("verified_credit_granted", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("resolved_by", sa.String(length=64), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["baseline_id"], ["audit_baselines.baseline_id"], name="fk_tasks_baseline", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["audit_id", "company_id"], ["audits.audit_id", "audits.company_id"], name="fk_tasks_audit_company", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["audit_id", "rule_id"], ["audit_rules.audit_id", "audit_rules.rule_id"], name="fk_tasks_audit_rule", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["outlet_id"], ["outlets.outlet_id"], name="fk_tasks_outlet", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["owner_user_id"], ["accounts.user_id"], name="fk_tasks_owner", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["issued_by"], ["accounts.user_id"], name="fk_tasks_issuer", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["resolved_by"], ["accounts.user_id"], name="fk_tasks_resolver", ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("task_id"),
        sa.UniqueConstraint("baseline_id", "rule_id", name="uq_tasks_baseline_rule"),
        sa.UniqueConstraint("task_id", "audit_id", name="uq_tasks_id_audit"),
        sa.CheckConstraint("revision >= 1", name="ck_tasks_revision_positive"),
        sa.CheckConstraint("status IN ('open', 'in_progress', 'awaiting_verification', 'resolved')", name="ck_tasks_status"),
        sa.CheckConstraint("weight_snapshot >= 1", name="ck_tasks_weight_positive"),
        sa.CheckConstraint("severity IN ('critical', 'major', 'minor')", name="ck_tasks_severity"),
        sa.CheckConstraint(
            "(verified_credit_granted = true AND status = 'resolved') OR (verified_credit_granted = false AND status <> 'resolved')",
            name="ck_tasks_credit_status_invariant",
        ),
    )
    op.create_index("ix_tasks_audit_status", "corrective_tasks", ["audit_id", "status"], unique=False)
    op.create_index("ix_tasks_outlet_status", "corrective_tasks", ["outlet_id", "status"], unique=False)

    op.create_table(
        "correction_proof_attempts",
        sa.Column("proof_id", sa.String(length=64), nullable=False),
        sa.Column("task_id", sa.String(length=64), nullable=False),
        sa.Column("audit_id", sa.String(length=64), nullable=False),
        sa.Column("attempt_number", sa.Integer(), nullable=False),
        sa.Column("submitted_by", sa.String(length=64), nullable=False),
        sa.Column("evidence_ids", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=24), server_default="pending_verification", nullable=False),
        sa.Column("submitted_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["task_id", "audit_id"], ["corrective_tasks.task_id", "corrective_tasks.audit_id"], name="fk_proof_attempts_task_audit", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["submitted_by"], ["accounts.user_id"], name="fk_proof_attempts_user", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("proof_id"),
        sa.UniqueConstraint("task_id", "attempt_number", name="uq_proof_attempts_task_num"),
        sa.UniqueConstraint("proof_id", "audit_id", name="uq_proof_attempts_id_audit"),
        sa.CheckConstraint("attempt_number >= 1", name="ck_proof_attempts_num_positive"),
        sa.CheckConstraint("status IN ('pending_verification', 'accepted', 'rejected', 'superseded')", name="ck_proof_attempts_status"),
    )
    op.create_index("ix_correction_proof_attempts_task_id", "correction_proof_attempts", ["task_id"], unique=False)
    op.create_index(
        "ux_proof_attempts_pending_per_task",
        "correction_proof_attempts",
        ["task_id"],
        unique=True,
        postgresql_where=sa.text("status = 'pending_verification'"),
    )

    op.create_table(
        "proof_verification_decisions",
        sa.Column("decision_id", sa.String(length=64), nullable=False),
        sa.Column("proof_id", sa.String(length=64), nullable=False),
        sa.Column("task_id", sa.String(length=64), nullable=False),
        sa.Column("auditor_user_id", sa.String(length=64), nullable=False),
        sa.Column("decision", sa.String(length=16), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["proof_id"], ["correction_proof_attempts.proof_id"], name="fk_proof_decisions_proof", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["task_id"], ["corrective_tasks.task_id"], name="fk_proof_decisions_task", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["auditor_user_id"], ["accounts.user_id"], name="fk_proof_decisions_auditor", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("decision_id"),
        sa.UniqueConstraint("proof_id", name="uq_proof_decisions_proof_id"),
        sa.CheckConstraint("decision IN ('accept', 'reject')", name="ck_proof_decisions_decision"),
    )

    # 6. Streaks, notifications, reports, idempotency
    op.create_table(
        "outlet_rule_streaks",
        sa.Column("outlet_id", sa.String(length=64), nullable=False),
        sa.Column("rule_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("consecutive_fail_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("last_audit_id", sa.String(length=64), nullable=True),
        sa.Column("last_baseline_id", sa.String(length=64), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["outlet_id"], ["outlets.outlet_id"], name="fk_streaks_outlet", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["last_audit_id"], ["audits.audit_id"], name="fk_streaks_audit", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["last_baseline_id"], ["audit_baselines.baseline_id"], name="fk_streaks_baseline", ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("outlet_id", "rule_fingerprint"),
        sa.CheckConstraint("consecutive_fail_count >= 0", name="ck_outlet_rule_streaks_nonneg"),
    )

    op.create_table(
        "notifications",
        sa.Column("notification_id", sa.String(length=64), nullable=False),
        sa.Column("company_id", sa.String(length=64), nullable=False),
        sa.Column("recipient_user_id", sa.String(length=64), nullable=False),
        sa.Column("audit_id", sa.String(length=64), nullable=True),
        sa.Column("task_id", sa.String(length=64), nullable=True),
        sa.Column("event_type", sa.String(length=48), nullable=False),
        sa.Column("dedupe_key", sa.String(length=255), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("deep_link", sa.String(length=255), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.company_id"], name="fk_notifications_company", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["recipient_user_id"], ["accounts.user_id"], name="fk_notifications_recipient", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["audit_id"], ["audits.audit_id"], name="fk_notifications_audit", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["task_id"], ["corrective_tasks.task_id"], name="fk_notifications_task", ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("notification_id"),
        sa.UniqueConstraint("recipient_user_id", "dedupe_key", name="uq_notifications_recipient_dedupe"),
    )
    op.create_index("ix_notifications_recipient_created", "notifications", ["recipient_user_id", "read_at", "created_at"], unique=False)

    op.create_table(
        "report_snapshots",
        sa.Column("report_id", sa.String(length=64), nullable=False),
        sa.Column("audit_id", sa.String(length=64), nullable=False),
        sa.Column("company_id", sa.String(length=64), nullable=False),
        sa.Column("report_type", sa.String(length=16), nullable=False),
        sa.Column("snapshot_ref", sa.String(length=128), nullable=False),
        sa.Column("audience", sa.String(length=24), nullable=False),
        sa.Column("renderer_version", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="queued", nullable=False),
        sa.Column("storage_key", sa.String(length=255), nullable=True),
        sa.Column("byte_size", sa.BigInteger(), nullable=True),
        sa.Column("sha256_hex", sa.String(length=64), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("requested_by", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["audit_id", "company_id"], ["audits.audit_id", "audits.company_id"], name="fk_report_snapshots_audit_company", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["requested_by"], ["accounts.user_id"], name="fk_report_snapshots_user", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("report_id"),
        sa.UniqueConstraint("storage_key"),
        sa.UniqueConstraint("audit_id", "report_type", "snapshot_ref", "audience", "renderer_version", name="uq_report_snapshots_cache_key"),
        sa.CheckConstraint("report_type IN ('baseline', 'interim', 'final')", name="ck_report_snapshots_type"),
        sa.CheckConstraint("audience IN ('internal_auditor', 'dealer')", name="ck_report_snapshots_audience"),
        sa.CheckConstraint("status IN ('queued', 'generating', 'ready', 'failed')", name="ck_report_snapshots_status"),
    )
    op.create_index("ix_report_snapshots_audit_id", "report_snapshots", ["audit_id"], unique=False)

    op.create_table(
        "idempotency_records",
        sa.Column("record_id", sa.String(length=64), nullable=False),
        sa.Column("company_id", sa.String(length=64), nullable=False),
        sa.Column("actor_user_id", sa.String(length=64), nullable=False),
        sa.Column("endpoint_key", sa.String(length=128), nullable=False),
        sa.Column("resource_id", sa.String(length=128), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("request_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("response_status", sa.Integer(), nullable=False),
        sa.Column("response_body", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.company_id"], name="fk_idempotency_company", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["actor_user_id"], ["accounts.user_id"], name="fk_idempotency_actor", ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("record_id"),
        sa.UniqueConstraint("company_id", "actor_user_id", "endpoint_key", "resource_id", "idempotency_key", name="uq_idempotency_scope"),
    )
    op.create_index("ix_idempotency_expires", "idempotency_records", ["expires_at"], unique=False)

    # 7. Versioned analysis_jobs: backfill historical purpose from submissions.submission_type,
    #    create partial unique indexes FIRST, then drop uq_analysis_jobs_submission_rule safely!
    op.add_column("analysis_jobs", sa.Column("job_purpose", sa.String(length=32), server_default="initial_review", nullable=False))
    op.add_column("analysis_jobs", sa.Column("verification_mode", sa.String(length=24), server_default="visual_only", nullable=False))
    op.add_column("analysis_jobs", sa.Column("proof_id", sa.String(length=64), nullable=True))
    op.add_column("analysis_jobs", sa.Column("input_version", sa.Integer(), server_default="1", nullable=False))
    op.add_column("analysis_jobs", sa.Column("privacy_disposition", sa.String(length=48), nullable=True))

    op.execute(
        sa.text(
            "UPDATE analysis_jobs AS aj "
            "SET job_purpose = CASE WHEN s.submission_type = 'retake' THEN 'retake_review' ELSE 'initial_review' END "
            "FROM submissions AS s "
            "WHERE aj.submission_id = s.submission_id AND aj.audit_id = s.audit_id"
        )
    )

    op.create_foreign_key(
        "fk_analysis_jobs_proof_audit",
        "analysis_jobs",
        "correction_proof_attempts",
        ["proof_id", "audit_id"],
        ["proof_id", "audit_id"],
        ondelete="CASCADE",
    )
    op.create_check_constraint(
        "ck_analysis_jobs_purpose", "analysis_jobs", "job_purpose IN ('initial_review', 'retake_review', 'correction_comparison')"
    )
    op.create_check_constraint(
        "ck_analysis_jobs_verification_mode", "analysis_jobs", "verification_mode IN ('visual_only', 'mixed', 'manual_only')"
    )
    op.create_check_constraint("ck_analysis_jobs_input_version_positive", "analysis_jobs", "input_version >= 1")
    op.create_check_constraint(
        "ck_analysis_jobs_purpose_proof_invariant",
        "analysis_jobs",
        "(job_purpose = 'correction_comparison' AND proof_id IS NOT NULL) OR "
        "(job_purpose IN ('initial_review', 'retake_review') AND proof_id IS NULL)",
    )
    op.create_check_constraint(
        "ck_analysis_jobs_privacy_disposition",
        "analysis_jobs",
        "privacy_disposition IS NULL OR privacy_disposition IN "
        "('cleared', 'blocked_consent_absent', 'blocked_consent_withdrawn', "
        "'blocked_uncertain_masking', 'blocked_insufficient_clearance')",
    )

    op.create_index(
        "ux_analysis_jobs_submission_noncorrection",
        "analysis_jobs",
        ["job_purpose", "submission_id", "rule_id", "input_version"],
        unique=True,
        postgresql_where=sa.text("proof_id IS NULL"),
    )
    op.create_index(
        "ux_analysis_jobs_correction_proof",
        "analysis_jobs",
        ["proof_id", "rule_id", "input_version"],
        unique=True,
        postgresql_where=sa.text("job_purpose = 'correction_comparison'"),
    )
    op.drop_constraint("uq_analysis_jobs_submission_rule", "analysis_jobs", type_="unique")


def downgrade() -> None:
    """Revert Batch 3 schema only when zero multi-job/correction rows exist."""
    op.create_unique_constraint("uq_analysis_jobs_submission_rule", "analysis_jobs", ["submission_id", "rule_id"])
    op.drop_index("ux_analysis_jobs_correction_proof", table_name="analysis_jobs")
    op.drop_index("ux_analysis_jobs_submission_noncorrection", table_name="analysis_jobs")
    op.drop_constraint("ck_analysis_jobs_privacy_disposition", "analysis_jobs", type_="check")
    op.drop_constraint("ck_analysis_jobs_purpose_proof_invariant", "analysis_jobs", type_="check")
    op.drop_constraint("ck_analysis_jobs_input_version_positive", "analysis_jobs", type_="check")
    op.drop_constraint("ck_analysis_jobs_verification_mode", "analysis_jobs", type_="check")
    op.drop_constraint("ck_analysis_jobs_purpose", "analysis_jobs", type_="check")
    op.drop_constraint("fk_analysis_jobs_proof_audit", "analysis_jobs", type_="foreignkey")
    op.drop_column("analysis_jobs", "privacy_disposition")
    op.drop_column("analysis_jobs", "input_version")
    op.drop_column("analysis_jobs", "proof_id")
    op.drop_column("analysis_jobs", "verification_mode")
    op.drop_column("analysis_jobs", "job_purpose")

    op.drop_index("ix_idempotency_expires", table_name="idempotency_records")
    op.drop_table("idempotency_records")
    op.drop_index("ix_report_snapshots_audit_id", table_name="report_snapshots")
    op.drop_table("report_snapshots")
    op.drop_index("ix_notifications_recipient_created", table_name="notifications")
    op.drop_table("notifications")
    op.drop_table("outlet_rule_streaks")
    op.drop_table("proof_verification_decisions")
    op.drop_index("ux_proof_attempts_pending_per_task", table_name="correction_proof_attempts")
    op.drop_index("ix_correction_proof_attempts_task_id", table_name="correction_proof_attempts")
    op.drop_table("correction_proof_attempts")
    op.drop_index("ix_tasks_outlet_status", table_name="corrective_tasks")
    op.drop_index("ix_tasks_audit_status", table_name="corrective_tasks")
    op.drop_table("corrective_tasks")
    op.drop_index("ix_audit_baseline_items_baseline_id", table_name="audit_baseline_items")
    op.drop_table("audit_baseline_items")
    op.drop_index("ix_audit_baselines_outlet_id", table_name="audit_baselines")
    op.drop_index("ix_audit_baselines_company_id", table_name="audit_baselines")
    op.drop_table("audit_baselines")
    op.drop_table("training_export_exclusions")
    op.drop_index("ix_evidence_derivations_evidence_id", table_name="evidence_derivations")
    op.drop_table("evidence_derivations")
    op.drop_index("ix_privacy_consents_audit_id", table_name="privacy_consents")
    op.drop_table("privacy_consents")
    op.drop_index("ix_reuse_candidates_audit_id", table_name="reuse_candidates")
    op.drop_table("reuse_candidates")
    op.drop_index("ix_submission_evidence_links_audit_id", table_name="submission_evidence_links")
    op.drop_index("ix_submission_evidence_links_submission_id", table_name="submission_evidence_links")
    op.drop_table("submission_evidence_links")

    op.drop_constraint("fk_evidence_intent", "evidence", type_="foreignkey")
    op.drop_constraint("fk_evidence_batch", "evidence", type_="foreignkey")
    op.drop_constraint("ck_evidence_purpose", "evidence", type_="check")
    for col in ("training_excluded", "privacy_redacted_at", "derived_privacy_key", "height", "width", "exif_orientation", "perceptual_hash_hex", "intent_id", "batch_id", "evidence_purpose"):
        op.drop_column("evidence", col)

    op.drop_index("ux_upload_intents_supersedes", table_name="upload_intents")
    op.drop_index("ix_upload_intents_status_expires", table_name="upload_intents")
    op.drop_index("ix_upload_intents_batch_id", table_name="upload_intents")
    op.drop_table("upload_intents")
    op.drop_index("ix_upload_batches_audit_id", table_name="upload_batches")
    op.drop_table("upload_batches")

    op.drop_constraint("ck_submissions_revision_positive", "submissions", type_="check")
    op.drop_column("submissions", "revision")

    op.drop_constraint("ck_audit_rules_verification_mode_snapshot", "audit_rules", type_="check")
    for col in ("suppressed_region_ids", "rule_fingerprint", "reference_sha256_snapshot", "verification_mode_snapshot", "source_question_id_snapshot", "focus_area_title_snapshot"):
        op.drop_column("audit_rules", col)

    op.drop_constraint("ck_audits_revision_positive", "audits", type_="check")
    op.drop_constraint("ck_audits_lifecycle_version", "audits", type_="check")
    op.drop_constraint("fk_audits_supersedes", "audits", type_="foreignkey")
    op.drop_constraint("fk_audits_superseded_by", "audits", type_="foreignkey")
    for col in ("unscorable_at", "closed_at", "supersede_reason", "supersedes_audit_id", "superseded_by_audit_id", "revision", "lifecycle_version"):
        op.drop_column("audits", col)
    op.drop_constraint("uq_audits_audit_company", "audits", type_="unique")
    op.drop_constraint("ck_audits_status", "audits", type_="check")
    op.create_check_constraint(
        "ck_audits_status",
        "audits",
        "status IN ('assigned', 'in_progress', 'submitted', 'in_review', 'retake_requested', 'resubmitted', 'review_completed')",
    )

    op.drop_constraint("ck_checklist_rules_answer_type_status", "checklist_rules", type_="check")
    op.drop_constraint("ck_checklist_rules_verification_mode", "checklist_rules", type_="check")
    op.drop_constraint("fk_checklist_rules_ref_approved_by", "checklist_rules", type_="foreignkey")
    op.drop_constraint("fk_checklist_rules_focus_area", "checklist_rules", type_="foreignkey")
    for col in (
        "rule_fingerprint", "reference_approved_at", "reference_approved_by",
        "allowed_evidence_types", "answer_type_status", "retake_guidance",
        "subject_linkage", "coverage_rule", "verification_mode", "stable_key",
        "source_question_id", "source_focus_id", "source_group_id", "focus_area_id",
    ):
        op.drop_column("checklist_rules", col)

    op.drop_constraint("ck_checklists_revision_positive", "checklists", type_="check")
    op.drop_constraint("ck_checklists_source_kind", "checklists", type_="check")
    for col in ("revision", "source_fingerprint", "source_kind"):
        op.drop_column("checklists", col)

    op.drop_table("required_view_slots")
    op.drop_table("focus_areas")
    op.drop_table("checklist_groups")
