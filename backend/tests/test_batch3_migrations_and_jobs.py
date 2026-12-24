"""Batch 3 database migration, legacy preservation, and analysis_jobs partial unique index tests."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from auditra.config import Settings, get_settings
from auditra.db import build_engine, build_session_factory, session_scope
from auditra.main import create_app
from auditra.models import AnalysisJob, Audit, Evidence, Submission
from auditra.seed import (
    CANONICAL_AUDITOR_USER_ID,
    CANONICAL_AUDIT_ID,
    CANONICAL_COMPANY_ID,
    CANONICAL_OUTLET_ID,
    CANONICAL_RULE_ID,
    seed_canonical_batch1,
)
from tests.pg_helpers import make_image_bytes, make_test_settings, truncate_all_tables


def test_migration_0003_to_0004_preserves_retake_job_purpose_and_webp(pg_engine, pg_test_url: str, tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("AUDITRA_DATABASE_URL", pg_test_url)
    get_settings.cache_clear()
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", pg_test_url.replace("%", "%%"))
    settings = make_test_settings(database_url=pg_test_url, storage_dir=tmp_path / "mig_storage")

    # Ensure prior tests' v3 rows (e.g. correction_open/closed/superseded) are cleared before downgrade test.
    truncate_all_tables(pg_engine)
    command.downgrade(cfg, "20261215_0003")
    engine = build_engine(settings)
    try:
        sf = build_session_factory(engine)
        with session_scope(sf) as s:
            s.execute(text("TRUNCATE TABLE companies, checklists, accounts, reference_images RESTART IDENTITY CASCADE"))
            now = datetime.now(timezone.utc)
            # Seed minimal Batch 1/2 rows using SQL compatible with 20261215_0003 schema
            for stmt_sql in (
                "INSERT INTO companies (company_id, name) VALUES (:cid, 'Voltra Retail')",
                "INSERT INTO accounts (user_id, email, full_name, role, status) VALUES ('usr_dealer_s17', 'dlr@v.test', 'Dealer', 'DEALER', 'active'), (:aud_uid, 'aud@v.test', 'Auditor', 'AUDITOR', 'active')",
                "INSERT INTO outlets (outlet_id, company_id, code, name, city, status, assigned_dealer_user_id) VALUES (:oid, :cid, 'VOL-S17', 'Voltra S17', 'Chandigarh', 'active', 'usr_dealer_s17')",
                "INSERT INTO checklists (checklist_id, version, title, status) VALUES ('chk_mig', '1.0.0', 'Mig', 'published')",
                "INSERT INTO checklist_rules (checklist_id, version, rule_id, title, category, criterion, required_view, evidence_required, weight, severity, na_eligible, reference_image_required, display_order) VALUES ('chk_mig', '1.0.0', :rid, 'Counter', 'ops', 'Crit', 'View', true, 1, 'major', false, false, 1)",
                "INSERT INTO audits (audit_id, company_id, outlet_id, checklist_id, checklist_version, assigned_auditor_user_id, assigned_auditor_display_name, status, due_at) VALUES (:aid, :cid, :oid, 'chk_mig', '1.0.0', :aud_uid, 'Auditor', 'submitted', :now)",
                "INSERT INTO audit_rules (audit_id, rule_id, checklist_id, checklist_version, last_upload_sequence) VALUES (:aid, :rid, 'chk_mig', '1.0.0', 0)",
                "INSERT INTO submissions (submission_id, audit_id, submission_version, submission_type, status, rule_evidence_map, idempotency_key, submitted_at) VALUES ('sub_init', :aid, 1, 'initial', 'submitted', '{}'::jsonb, 'k1', :now), ('sub_ret', :aid, 2, 'retake', 'submitted', '{}'::jsonb, 'k2', :now)",
                "INSERT INTO analysis_jobs (job_id, submission_id, submission_version, audit_id, rule_id, status, attempt_count, max_attempts) VALUES ('job_init', 'sub_init', 1, :aid, :rid, 'completed', 1, 3), ('job_ret', 'sub_ret', 2, :aid, :rid, 'completed', 1, 3)",
                "INSERT INTO evidence (evidence_id, audit_id, rule_id, uploaded_by, upload_sequence, storage_key, media_type, byte_size, sha256_hex) VALUES ('ev_webp_legacy', :aid, :rid, 'usr_dealer_s17', 99, 'ev_webp_legacy.webp', 'image/webp', 123, :sha)",
            ):
                s.execute(
                    text(stmt_sql),
                    {
                        "cid": CANONICAL_COMPANY_ID,
                        "aud_uid": CANONICAL_AUDITOR_USER_ID,
                        "oid": CANONICAL_OUTLET_ID,
                        "aid": CANONICAL_AUDIT_ID,
                        "rid": CANONICAL_RULE_ID,
                        "now": now,
                        "sha": "a" * 64,
                    },
                )
    finally:
        engine.dispose()
        # Always restore schema to head even if seeding raises
        command.upgrade(cfg, "head")

    engine2 = build_engine(settings)
    try:
        with build_session_factory(engine2)() as s:
            init_purpose = s.execute(
                text("SELECT job_purpose FROM analysis_jobs WHERE job_id = 'job_init'")
            ).scalar_one()
            ret_purpose = s.execute(
                text("SELECT job_purpose FROM analysis_jobs WHERE job_id = 'job_ret'")
            ).scalar_one()
            webp_purpose = s.execute(
                text("SELECT media_type, evidence_purpose FROM evidence WHERE evidence_id = 'ev_webp_legacy'")
            ).one()
            assert init_purpose == "initial_review"
            assert ret_purpose == "retake_review"
            assert webp_purpose == ("image/webp", "submission")
    finally:
        engine2.dispose()


def test_partial_unique_indexes_allow_multiple_correction_proofs_and_block_dupes(seeded_pg: Settings) -> None:
    engine = build_engine(seeded_pg)
    try:
        sf = build_session_factory(engine)
        with session_scope(sf) as s:
            now = datetime.now(timezone.utc)
            s.add(
                Submission(
                    submission_id="sub_pui",
                    audit_id=CANONICAL_AUDIT_ID,
                    submission_version=1,
                    submission_type="initial",
                    status="submitted",
                    rule_evidence_map={},
                )
            )
            s.flush()
            # Baseline + task + two proof attempts needed for FK fk_analysis_jobs_proof_audit
            s.execute(
                text(
                    "INSERT INTO audit_baselines (baseline_id, audit_id, company_id, outlet_id, approved_by, approved_at, audit_revision, "
                    "total_scorable_weight_t, passed_weight_p, failed_weight_f, exempt_weight, coverage_numerator, "
                    "original_score_num, original_score_den, original_score_display, original_grade) "
                    "VALUES ('bsl_1', :aid, :cid, :oid, :uid, :now, 1, 10, 0, 10, 0, 1000, 0, 10, '0.0', 'Poor')"
                ),
                {"aid": CANONICAL_AUDIT_ID, "cid": CANONICAL_COMPANY_ID, "oid": CANONICAL_OUTLET_ID, "uid": CANONICAL_AUDITOR_USER_ID, "now": now},
            )
            s.execute(
                text(
                    "INSERT INTO corrective_tasks (task_id, audit_id, baseline_id, company_id, outlet_id, rule_id, owner_user_id, issued_by, weight_snapshot, severity, instruction, proof_requirement, due_at) "
                    "VALUES ('tsk_1', :aid, 'bsl_1', :cid, :oid, :rid, 'usr_dealer_s17', :uid, 10, 'major', 'fix', 'photo', :now)"
                ),
                {"aid": CANONICAL_AUDIT_ID, "cid": CANONICAL_COMPANY_ID, "oid": CANONICAL_OUTLET_ID, "rid": CANONICAL_RULE_ID, "uid": CANONICAL_AUDITOR_USER_ID, "now": now},
            )
            s.execute(
                text(
                    "INSERT INTO correction_proof_attempts (proof_id, task_id, audit_id, attempt_number, submitted_by, evidence_ids, status) "
                    "VALUES ('prf_1', 'tsk_1', :aid, 1, 'usr_dealer_s17', '[\"ev_1\"]'::jsonb, 'rejected'), "
                    "('prf_2', 'tsk_1', :aid, 2, 'usr_dealer_s17', '[\"ev_2\"]'::jsonb, 'pending_verification')"
                ),
                {"aid": CANONICAL_AUDIT_ID},
            )
            # 1 non-correction initial_review job + 2 correction_comparison jobs for distinct proofs on same (submission_id, rule_id)
            s.add(
                AnalysisJob(
                    job_id="j_init",
                    submission_id="sub_pui",
                    submission_version=1,
                    audit_id=CANONICAL_AUDIT_ID,
                    rule_id=CANONICAL_RULE_ID,
                    job_purpose="initial_review",
                    input_version=1,
                    status="completed",
                )
            )
            s.add(
                AnalysisJob(
                    job_id="j_corr_1",
                    submission_id="sub_pui",
                    submission_version=1,
                    audit_id=CANONICAL_AUDIT_ID,
                    rule_id=CANONICAL_RULE_ID,
                    job_purpose="correction_comparison",
                    proof_id="prf_1",
                    input_version=1,
                    status="completed",
                )
            )
            s.add(
                AnalysisJob(
                    job_id="j_corr_2",
                    submission_id="sub_pui",
                    submission_version=1,
                    audit_id=CANONICAL_AUDIT_ID,
                    rule_id=CANONICAL_RULE_ID,
                    job_purpose="correction_comparison",
                    proof_id="prf_2",
                    input_version=2,
                    status="pending",
                )
            )
            s.flush()

        # Duplicate non-correction job for same (job_purpose, submission_id, rule_id, input_version) fails cleanly
        with pytest.raises(IntegrityError):
            with session_scope(sf) as s:
                s.add(
                    AnalysisJob(
                        job_id="j_init_dup",
                        submission_id="sub_pui",
                        submission_version=1,
                        audit_id=CANONICAL_AUDIT_ID,
                        rule_id=CANONICAL_RULE_ID,
                        job_purpose="initial_review",
                        input_version=1,
                        status="pending",
                    )
                )

        # Duplicate correction job for same (proof_id, rule_id, input_version) fails cleanly
        with pytest.raises(IntegrityError):
            with session_scope(sf) as s:
                s.add(
                    AnalysisJob(
                        job_id="j_corr_dup",
                        submission_id="sub_pui",
                        submission_version=1,
                        audit_id=CANONICAL_AUDIT_ID,
                        rule_id=CANONICAL_RULE_ID,
                        job_purpose="correction_comparison",
                        proof_id="prf_1",
                        input_version=1,
                        status="pending",
                    )
                )
    finally:
        engine.dispose()
