"""End-to-end regression tests for Batch 3 final completion gaps:
A. Mandatory per-failure task_specs on v3 baseline approval + eligible_owners + idempotency fingerprint.
B. Authorized local privacy clearance workflow (evidence/proof/reference), pixel verification,
   zero raw fallback, retry-after-clearance, and recording-fake positive flow.
C. Multi-tenant admin isolation, active account checks, deadline_revision deduplication,
   and automatic standalone worker overdue notification sweeps.
D. Safe unique owned disposable demo database allocation & collision refusal.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
from io import BytesIO
from pathlib import Path
import sys

from fastapi.testclient import TestClient
from PIL import Image
import pytest
from sqlalchemy import select

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from scripts.run_live_b3_demo import (
    create_owned_demo_db,
    drop_owned_demo_db,
    generate_owned_demo_db_name,
    resolve_demo_db_url,
)
from auditra.config import Settings
from auditra.db import build_engine, build_session_factory, session_scope
from auditra.main import create_app
from auditra.models import (
    Account,
    AnalysisFinding,
    AnalysisJob,
    Audit,
    AuditRule,
    Checklist,
    ChecklistRule,
    Company,
    Evidence,
    EvidenceDerivation,
    Notification,
    Outlet,
    ReferenceImage,
)
from auditra.services.jobs import process_one_job
from auditra.services.notifications import sweep_overdue_notifications
from auditra.services.privacy_pipeline import _MASK_FILL_RGB
from auditra.services.storage import LocalEvidenceStorage
from auditra.vision.contracts import (
    AnalysisJobResult,
    ProcessingStatus,
    ProposedFindingV2,
    ProposedOutcome,
)
from auditra.worker import AnalysisWorker
from tests.b2_helpers import create_active_account, csrf_headers, login_client
from tests.pg_helpers import make_image_bytes


class _RecordingAnalyzer:
    def __init__(self) -> None:
        self.calls: list[object] = []

    def analyze_job(self, job):
        self.calls.append(job)
        extra: dict[str, object] = {}
        if "job_purpose" in getattr(ProposedFindingV2, "model_fields", {}):
            extra["job_purpose"] = job.job_purpose
        if "proof_id" in getattr(ProposedFindingV2, "model_fields", {}):
            extra["proof_id"] = job.proof_id
        return AnalysisJobResult(
            finding=ProposedFindingV2(
                finding_id=f"fnd_rec_{len(self.calls)}",
                job_id=job.job_id,
                audit_id=job.audit_id,
                rule_id=job.rule_id,
                submission_id=job.submission_id,
                submission_version=job.submission_version,
                evidence_ids=[e.evidence_id for e in job.evidence_items],
                processing_status=ProcessingStatus.COMPLETED,
                proposed_outcome=ProposedOutcome.PASS,
                observation="Advisory check passed on cleared derived bytes.",
                model_name="recording-fake-v1",
                prompt_version=job.prompt_version,
                **extra,
            )
        )


def _setup_v3_env(seeded_pg: Settings):
    create_active_account(seeded_pg, user_id="usr_adm_c", email="adm.c@voltra.example", full_name="Admin C", role="ADMIN", password="Password123!")
    create_active_account(seeded_pg, user_id="usr_aud_c", email="aud.c@voltra.example", full_name="Auditor C", role="AUDITOR", password="Password123!")
    create_active_account(seeded_pg, user_id="usr_aud_other", email="aud.other@voltra.example", full_name="Other Auditor", role="AUDITOR", password="Password123!")
    create_active_account(seeded_pg, user_id="usr_dealer_s17", email="dlr.c@voltra.example", full_name="Dealer S17", role="DEALER", password="Password123!")

    app = create_app(seeded_pg)
    adm, aud, aud_other, dlr = TestClient(app), TestClient(app), TestClient(app), TestClient(app)
    adm_csrf = login_client(adm, email="adm.c@voltra.example", password="Password123!")
    aud_csrf = login_client(aud, email="aud.c@voltra.example", password="Password123!")
    aud_other_csrf = login_client(aud_other, email="aud.other@voltra.example", password="Password123!")
    dlr_csrf = login_client(dlr, email="dlr.c@voltra.example", password="Password123!")

    created = adm.post(
        "/api/v1/audits",
        json={
            "outlet_id": "outlet_voltra_s17",
            "checklist_id": "chk_retail_compliance",
            "checklist_version": "1.0.0",
            "assigned_auditor_user_id": "usr_aud_c",
            "due_at": (datetime.now(timezone.utc) + timedelta(days=5)).isoformat(),
            "lifecycle_version": "v3",
        },
        headers=csrf_headers(adm_csrf),
    )
    assert created.status_code == 201
    aid = created.json()["audit_id"]
    return app, aid, (adm, adm_csrf), (aud, aud_csrf), (aud_other, aud_other_csrf), (dlr, dlr_csrf)


def _upload_and_finalize(dlr: TestClient, dlr_csrf: str, aid: str, rule_id: str, img_bytes: bytes, key: str) -> str:
    bat = dlr.post(f"/api/v1/audits/{aid}/upload-batches", json={"purpose": "submission"}, headers=csrf_headers(dlr_csrf)).json()
    intent = dlr.post(
        f"/api/v1/audits/{aid}/upload-intents",
        json={
            "batch_id": bat["batch_id"],
            "batch_revision": bat["revision"],
            "rule_id": rule_id,
            "upload_mode": "local_multipart",
            "declared_media_type": "image/jpeg",
            "declared_byte_size": len(img_bytes),
            "declared_sha256_hex": hashlib.sha256(img_bytes).hexdigest(),
        },
        headers={**csrf_headers(dlr_csrf), "Idempotency-Key": f"int-{key}"},
    ).json()
    fin = dlr.post(
        f"/api/v1/audits/{aid}/upload-intents/{intent['intent_id']}/finalize",
        files={"file": (f"{key}.jpg", img_bytes, "image/jpeg")},
        headers={**csrf_headers(dlr_csrf), "If-Match": f'"{intent["batch_revision"]}"', "Idempotency-Key": f"fin-{key}"},
    )
    assert fin.status_code == 201, fin.text
    return fin.json()["evidence_id"]


def _make_img(fmt: str, size=(120, 90), color=(40, 120, 200)) -> bytes:
    buf = BytesIO()
    Image.new("RGB", size, color).save(buf, format=fmt)
    return buf.getvalue()


def test_mandatory_task_specs_eligible_owners_and_idempotency(seeded_pg: Settings) -> None:
    _app, aid, (adm, adm_csrf), (aud, aud_csrf), _other, (dlr, dlr_csrf) = _setup_v3_env(seeded_pg)

    # Discover all rules on the audit
    detail = aud.get(f"/api/v1/audits/{aid}").json()
    rule_ids = [r["rule_id"] for r in detail["rules"]]
    assert len(rule_ids) >= 1
    img = _make_img("JPEG", (120, 90), (40, 120, 200))
    for i, rid in enumerate(rule_ids):
        _upload_and_finalize(dlr, dlr_csrf, aid, rid, img, f"ts_{i}")

    cur_rev = dlr.get(f"/api/v1/audits/{aid}").json()["revision"]
    sub = dlr.post(
        f"/api/v1/audits/{aid}/submissions",
        json={"idempotency_key": "sub-ts-1", "submission_type": "initial"},
        headers={**csrf_headers(dlr_csrf), "If-Match": f'"{cur_rev}"', "Idempotency-Key": "sub-ts-1"},
    )
    assert sub.status_code == 202, sub.text

    # Mark first rule FAIL, all others PASS
    fail_rid = rule_ids[0]
    for rid in rule_ids:
        dec = aud.post(
            f"/api/v1/audits/{aid}/rules/{rid}/decision",
            json={
                "decision_type": "manual_decision",
                "final_outcome": "fail" if rid == fail_rid else "pass",
                "reason": "Clear failure defect." if rid == fail_rid else "Looks compliant.",
            },
            headers=csrf_headers(aud_csrf),
        )
        assert dec.status_code == 200, dec.text

    prev_resp = aud.get(f"/api/v1/audits/{aid}/approval-preview")
    assert prev_resp.status_code == 200
    prev = prev_resp.json()
    rev = prev["revision"]
    owner_ids = {o["user_id"] for o in prev["eligible_owners"]}
    # Strictly DEALER-only: assigned auditor, admin, and unrelated auditors must NOT be offered!
    assert owner_ids == {"usr_dealer_s17"}
    assert prev["eligible_owners"][0]["role"] == "DEALER"

    # 1. Omitting task_specs on v3 with confirmed failures MUST return 422!
    no_specs = aud.post(
        f"/api/v1/audits/{aid}/complete-review",
        json={"summary_note": "Trying to bypass task_specs"},
        headers={**csrf_headers(aud_csrf), "If-Match": f'"{rev}"', "Idempotency-Key": "apr-nospec"},
    )
    assert no_specs.status_code == 422, no_specs.text

    # 2. Naive due_at rejected (422)
    naive_res = aud.post(
        f"/api/v1/audits/{aid}/complete-review",
        json={
            "task_specs": [{
                "rule_id": fail_rid,
                "owner_user_id": "usr_dealer_s17",
                "instruction": "Replace signage panel",
                "proof_requirement": "Wide exterior daylight photo",
                "severity": "major",
                "due_at": "2030-01-01T10:00:00",
            }]
        },
        headers={**csrf_headers(aud_csrf), "If-Match": f'"{rev}"', "Idempotency-Key": "apr-naive"},
    )
    assert naive_res.status_code == 422

    # 3. Forged owners rejected (422): assigned AUDITOR, ADMIN, unrelated AUDITOR, nonexistent ID
    future_iso = (datetime.now(timezone.utc) + timedelta(days=5)).isoformat()
    for idx_bad, bad_owner_id in enumerate(("usr_aud_c", "usr_adm_c", "usr_aud_other", "usr_does_not_exist")):
        bad_owner = aud.post(
            f"/api/v1/audits/{aid}/complete-review",
            json={
                "task_specs": [{
                    "rule_id": fail_rid,
                    "owner_user_id": bad_owner_id,
                    "instruction": "Replace signage panel",
                    "proof_requirement": "Wide exterior daylight photo",
                    "severity": "major",
                    "due_at": future_iso,
                }]
            },
            headers={**csrf_headers(aud_csrf), "If-Match": f'"{rev}"', "Idempotency-Key": f"apr-badowner-{idx_bad}"},
        )
        assert bad_owner.status_code == 422, f"Expected 422 for {bad_owner_id}, got {bad_owner.status_code}: {bad_owner.text}"

    # 4. Valid explicit task_specs succeeds atomically!
    future_due = (datetime.now(timezone.utc) + timedelta(days=5)).replace(microsecond=0).isoformat()
    valid_spec = {
        "rule_id": fail_rid,
        "owner_user_id": "usr_dealer_s17",
        "instruction": "Replace weathered fascia signage panel",
        "proof_requirement": "Upload clear wide-angle daylight exterior photo",
        "severity": "critical",
        "due_at": future_due,
    }
    ok = aud.post(
        f"/api/v1/audits/{aid}/complete-review",
        json={"summary_note": "Approved with task spec", "task_specs": [valid_spec]},
        headers={**csrf_headers(aud_csrf), "If-Match": f'"{rev}"', "Idempotency-Key": "apr-ok-1"},
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["status"] == "correction_open"
    assert len(ok.json()["task_ids_created"]) == 1

    # 5. Exact replay returns X-Idempotent-Replay: true BEFORE stale ETag check
    replay = aud.post(
        f"/api/v1/audits/{aid}/complete-review",
        json={"summary_note": "Approved with task spec", "task_specs": [valid_spec]},
        headers={**csrf_headers(aud_csrf), "If-Match": f'"{rev}"', "Idempotency-Key": "apr-ok-1"},
    )
    assert replay.status_code == 200
    assert replay.headers.get("x-idempotent-replay") == "true"

    # 6. Same key with changed task_spec returns 409 IDEMPOTENCY_CONFLICT
    changed_spec = {**valid_spec, "instruction": "Changed remediation instruction"}
    conflict = aud.post(
        f"/api/v1/audits/{aid}/complete-review",
        json={"summary_note": "Approved with task spec", "task_specs": [changed_spec]},
        headers={**csrf_headers(aud_csrf), "If-Match": f'"{rev}"', "Idempotency-Key": "apr-ok-1"},
    )
    assert conflict.status_code == 409

    # 7. Fresh key with stale ETag returns 412
    stale = aud.post(
        f"/api/v1/audits/{aid}/complete-review",
        json={"summary_note": "Approved with task spec", "task_specs": [valid_spec]},
        headers={**csrf_headers(aud_csrf), "If-Match": f'"{rev}"', "Idempotency-Key": "apr-stale-2"},
    )
    assert stale.status_code == 412
    del adm


def test_privacy_clearance_workflow_reference_gate_and_retry(seeded_pg: Settings) -> None:
    _app, aid, (adm, adm_csrf), (aud, aud_csrf), (aud_other, aud_other_csrf), (dlr, dlr_csrf) = _setup_v3_env(seeded_pg)

    detail = aud.get(f"/api/v1/audits/{aid}").json()
    rid = detail["rules"][0]["rule_id"]

    # Attach a reference image to rule 0 via DB directly for test isolation (real reference endpoint works on drafts)
    storage = LocalEvidenceStorage(seeded_pg.resolve_evidence_storage_dir())
    ref_bytes = _make_img("JPEG", (120, 90), (20, 180, 90))
    ref_key = "ref_priv_gate_test.jpg"
    storage.put_bytes(ref_key, ref_bytes, content_type="image/jpeg")
    eng = build_engine(seeded_pg)
    sf = build_session_factory(eng)
    try:
        with session_scope(sf) as s:
            ref = ReferenceImage(
                reference_image_id="ref_priv_gate",
                storage_key=ref_key,
                media_type="image/jpeg",
                byte_size=len(ref_bytes),
                sha256_hex=hashlib.sha256(ref_bytes).hexdigest(),
                uploaded_by="usr_adm_c",
            )
            s.add(ref)
            s.flush()
            ar = s.get(AuditRule, (aid, rid))
            assert ar is not None
            ar.reference_image_id_snapshot = "ref_priv_gate"
            ar.reference_image_required_snapshot = True

        img = _make_img("JPEG", (120, 90), (200, 100, 50))
        ev_id = _upload_and_finalize(dlr, dlr_csrf, aid, rid, img, "priv1")
        # Upload remaining rules so submit succeeds
        for other_r in detail["rules"][1:]:
            _upload_and_finalize(dlr, dlr_csrf, aid, other_r["rule_id"], img, f"oth_{other_r['rule_id']}")

        # RBAC: ADMIN, DEALER, and unassigned auditor MUST get 403 on evidence privacy-clearance
        for bad_client, bad_csrf in ((adm, adm_csrf), (dlr, dlr_csrf), (aud_other, aud_other_csrf)):
            r403 = bad_client.post(
                f"/api/v1/audits/{aid}/evidence/{ev_id}/privacy-clearance",
                json={"decision": "clear_no_mask", "mask_regions": [], "reason": "Unauthorized attempt"},
                headers=csrf_headers(bad_csrf),
            )
            assert r403.status_code == 403

        # While consent is absent, masking stores derivation locally BUT keeps disposition blocked!
        masked_no_consent = aud.post(
            f"/api/v1/audits/{aid}/evidence/{ev_id}/privacy-clearance",
            json={
                "decision": "clear_with_masks",
                "mask_regions": [{"x_min": 0.1, "y_min": 0.1, "x_max": 0.6, "y_max": 0.6, "reason": "license_plate"}],
                "reason": "Masked plate region",
            },
            headers=csrf_headers(aud_csrf),
        )
        assert masked_no_consent.status_code == 200, masked_no_consent.text
        assert masked_no_consent.json()["privacy_disposition"] == "blocked_consent_absent"
        assert masked_no_consent.json()["cleared_by_user_id"] == "usr_aud_c"
        assert masked_no_consent.json()["reviewer_role"] == "AUDITOR"

        # Submit audit -> worker runs with ZERO provider calls due to absent consent
        cur_rev = dlr.get(f"/api/v1/audits/{aid}").json()["revision"]
        sub = dlr.post(
            f"/api/v1/audits/{aid}/submissions",
            json={"idempotency_key": "sub-priv-1", "submission_type": "initial"},
            headers={**csrf_headers(dlr_csrf), "If-Match": f'"{cur_rev}"', "Idempotency-Key": "sub-priv-1"},
        )
        assert sub.status_code == 202
        spy = _RecordingAnalyzer()
        while process_one_job(sf, storage=storage, analyzer=spy, settings=seeded_pg) is not None:
            pass
        assert len(spy.calls) == 0  # fail-closed!

        # Find the privacy-blocked job for rid
        with session_scope(sf) as s:
            job_row = s.execute(
                select(AnalysisJob).where(AnalysisJob.audit_id == aid, AnalysisJob.rule_id == rid)
            ).scalar_one()
            job_id = job_row.job_id
            assert job_row.privacy_disposition == "blocked_consent_absent"

        # Retry before consent MUST fail 409
        r_blocked = aud.post(f"/api/v1/jobs/{job_id}/retry", headers=csrf_headers(aud_csrf))
        assert r_blocked.status_code == 409

        # Dealer grants consent
        cur_rev = dlr.get(f"/api/v1/audits/{aid}").json()["revision"]
        c_res = dlr.post(
            f"/api/v1/audits/{aid}/consent",
            json={"decision": "granted", "consent_version": "v1.0"},
            headers={**csrf_headers(dlr_csrf), "If-Match": f'"{cur_rev}"', "Idempotency-Key": "cns-grant-1"},
        )
        assert c_res.status_code == 201

        # Auditor clears evidence WITH opaque mask box -> cleared!
        cleared_ev = aud.post(
            f"/api/v1/audits/{aid}/evidence/{ev_id}/privacy-clearance",
            json={
                "decision": "clear_with_masks",
                "mask_regions": [{"x_min": 0.1, "y_min": 0.1, "x_max": 0.6, "y_max": 0.6, "reason": "license_plate"}],
                "reason": "Verified masked region",
            },
            headers=csrf_headers(aud_csrf),
        )
        assert cleared_ev.status_code == 200
        assert cleared_ev.json()["privacy_disposition"] == "cleared"

        # Verify actual rendered derived JPEG pixels in center of mask match _MASK_FILL_RGB (within JPEG tolerance)
        with session_scope(sf) as s:
            drv = s.execute(
                select(EvidenceDerivation)
                .where(EvidenceDerivation.evidence_id == ev_id)
                .order_by(EvidenceDerivation.created_at.desc(), EvidenceDerivation.derivation_id.desc())
                .limit(1)
            ).scalar_one()
            assert drv.storage_key is not None
            derived_bytes = storage.get_bytes(drv.storage_key)
            assert drv.source_sha256_hex == hashlib.sha256(img).hexdigest()
            assert drv.clearance_decision == "clear_with_masks"
        with Image.open(BytesIO(derived_bytes)) as dimg:
            px = dimg.getpixel((int(0.35 * dimg.width), int(0.35 * dimg.height)))
            for ch, expected in zip(px, _MASK_FILL_RGB):
                assert abs(ch - expected) <= 10, f"Mask pixel {px} too far from {_MASK_FILL_RGB}"

        # Retry MUST still fail 409 because the template REFERENCE image is NOT yet privacy-cleared!
        r_ref_blocked = aud.post(f"/api/v1/jobs/{job_id}/retry", headers=csrf_headers(aud_csrf))
        assert r_ref_blocked.status_code == 409

        # ADMIN clears reference image via narrowly scoped reference privacy endpoint
        ref_clear = adm.post(
            "/api/v1/reference-images/ref_priv_gate/privacy-clearance",
            json={"decision": "clear_no_mask", "mask_regions": [], "reason": "Approved synthetic reference graphic."},
            headers=csrf_headers(adm_csrf),
        )
        assert ref_clear.status_code == 200, ref_clear.text
        assert ref_clear.json()["privacy_disposition"] == "cleared"

        # Now explicit retry succeeds AND worker sends ONLY cleared derived bytes (both evidence and reference)!
        r_ok = aud.post(f"/api/v1/jobs/{job_id}/retry", headers=csrf_headers(aud_csrf))
        assert r_ok.status_code == 200, r_ok.text
        assert r_ok.json()["status"] == "pending"

        process_one_job(sf, storage=storage, analyzer=spy, settings=seeded_pg)
        assert len(spy.calls) == 1
        sent = spy.calls[0]
        assert sent.evidence_items[0].image_bytes == derived_bytes
        assert sent.evidence_items[0].image_bytes != img  # never raw!

        # Single non-duplicate finding written
        with session_scope(sf) as s:
            fnds = s.execute(select(AnalysisFinding).where(AnalysisFinding.job_id == job_id)).scalars().all()
            assert len(fnds) == 1
            assert fnds[0].model_name == "recording-fake-v1"
    finally:
        eng.dispose()


def test_overdue_sweep_tenant_isolation_deadline_rev_and_worker(seeded_pg: Settings) -> None:
    eng = build_engine(seeded_pg)
    sf = build_session_factory(eng)
    storage = LocalEvidenceStorage(seeded_pg.resolve_evidence_storage_dir())
    now = datetime.now(timezone.utc)
    try:
        with session_scope(sf) as s:
            s.add_all([
                Company(company_id="comp_iso_a", name="Company A"),
                Company(company_id="comp_iso_b", name="Company B"),
            ])
            s.flush()
            s.add_all([
                Account(user_id="adm_iso_a", email="adma@iso.local", full_name="Admin A", role="ADMIN", status="active", company_id="comp_iso_a"),
                Account(user_id="adm_iso_b", email="admb@iso.local", full_name="Admin B", role="ADMIN", status="active", company_id="comp_iso_b"),
                Account(user_id="aud_iso_a", email="auda@iso.local", full_name="Aud A", role="AUDITOR", status="active", company_id="comp_iso_a"),
                Account(user_id="dlr_iso_a", email="dlra@iso.local", full_name="Dlr A", role="DEALER", status="active", company_id="comp_iso_a"),
                Account(user_id="dlr_iso_dis", email="dlrd@iso.local", full_name="Dlr Dis", role="DEALER", status="disabled", company_id="comp_iso_b"),
            ])
            s.flush()
            s.add_all([
                Outlet(outlet_id="out_iso_a", company_id="comp_iso_a", code="ISO-A", name="Out A", city="Pune", status="active", assigned_dealer_user_id="dlr_iso_a"),
                Outlet(outlet_id="out_iso_b", company_id="comp_iso_b", code="ISO-B", name="Out B", city="Delhi", status="active", assigned_dealer_user_id="dlr_iso_dis"),
            ])
            s.flush()
            s.add(Checklist(checklist_id="chk_iso", version="1.0.0", title="Iso", status="published", source_kind="manual", revision=1, published_at=now))
            s.flush()
            s.add(ChecklistRule(checklist_id="chk_iso", version="1.0.0", rule_id="r_iso", title="Rule Iso", category="ops", criterion="Check", required_view="Front", weight=10, severity="major", display_order=1))
            s.flush()
            due_v1 = datetime(2026, 12, 1, 12, 0, 10, tzinfo=timezone.utc)
            s.add_all([
                Audit(audit_id="aud_iso_a", company_id="comp_iso_a", outlet_id="out_iso_a", checklist_id="chk_iso", checklist_version="1.0.0", assigned_auditor_user_id="aud_iso_a", assigned_auditor_display_name="Aud A", status="assigned", lifecycle_version="v3", revision=1, deadline_revision=1, due_at=due_v1),
                Audit(audit_id="aud_iso_b", company_id="comp_iso_b", outlet_id="out_iso_b", checklist_id="chk_iso", checklist_version="1.0.0", assigned_auditor_user_id="aud_iso_a", assigned_auditor_display_name="Aud A", status="assigned", lifecycle_version="v3", revision=1, deadline_revision=1, due_at=due_v1),
                Audit(audit_id="aud_iso_closed", company_id="comp_iso_a", outlet_id="out_iso_a", checklist_id="chk_iso", checklist_version="1.0.0", assigned_auditor_user_id="aud_iso_a", assigned_auditor_display_name="Aud A", status="closed", lifecycle_version="v3", revision=1, deadline_revision=1, due_at=due_v1),
            ])
            s.flush()

        # Exact boundary: at due_v1 (now == due), NOT overdue!
        with session_scope(sf) as s:
            assert sweep_overdue_notifications(s, now=due_v1) == 0

        # 1 microsecond past due: emits strictly tenant-isolated alerts!
        after_due = due_v1 + timedelta(seconds=1)
        with session_scope(sf) as s:
            cnt = sweep_overdue_notifications(s, now=after_due)
            assert cnt == 3  # comp_iso_a: adm_iso_a + dlr_iso_a; comp_iso_b: adm_iso_b (dlr_iso_dis disabled!)
            rows = s.execute(select(Notification).where(Notification.event_type == "task_overdue")).scalars().all()
            pairs = {(r.audit_id, r.recipient_user_id) for r in rows}
            assert pairs == {
                ("aud_iso_a", "adm_iso_a"),
                ("aud_iso_a", "dlr_iso_a"),
                ("aud_iso_b", "adm_iso_b"),
            }
            # Zero cross-tenant leakage & zero closed alerts
            assert ("aud_iso_a", "adm_iso_b") not in pairs
            assert ("aud_iso_b", "adm_iso_a") not in pairs
            assert all(r.audit_id != "aud_iso_closed" for r in rows)

        # Repeat sweep emits 0 duplicates!
        with session_scope(sf) as s:
            assert sweep_overdue_notifications(s, now=after_due + timedelta(minutes=5)) == 0

        # Same-minute deadline edit (12:00:10Z -> 12:00:45Z) with bumped deadline_revision emits fresh alert!
        with session_scope(sf) as s:
            a = s.get(Audit, "aud_iso_a")
            assert a is not None
            a.due_at = datetime(2026, 12, 1, 12, 0, 45, tzinfo=timezone.utc)
            a.deadline_revision = 2
        with session_scope(sf) as s:
            assert sweep_overdue_notifications(s, now=datetime(2026, 12, 1, 12, 1, 0, tzinfo=timezone.utc)) == 2

        # Standalone AnalysisWorker.run(max_iterations=1) invokes sweep automatically without manual script!
        with session_scope(sf) as s:
            a2 = s.get(Audit, "aud_iso_a")
            assert a2 is not None
            a2.due_at = datetime(2026, 12, 1, 12, 0, 50, tzinfo=timezone.utc)
            a2.deadline_revision = 3
        worker = AnalysisWorker(session_factory=sf, storage=storage, settings=seeded_pg)
        worker.run(max_iterations=1)
        with session_scope(sf) as s:
            drev3 = s.execute(
                select(Notification).where(Notification.dedupe_key.like("overdue:audit:aud_iso_a:drev3:%"))
            ).scalars().all()
            assert len(drev3) == 2
    finally:
        eng.dispose()


def test_demo_db_harness_refuses_collisions_and_non_local(seeded_pg: Settings) -> None:
    # Non-loopback host refused
    with pytest.raises(RuntimeError, match="non-local"):
        resolve_demo_db_url(
            generate_owned_demo_db_name(),
            base_url_override="postgresql+psycopg://user:pw@db.example.com:5432/postgres",
        )
    # Unsafe DB name refused
    with pytest.raises(ValueError, match="Unsafe"):
        resolve_demo_db_url("auditra_dev")

    # Pre-existing DB collision MUST refuse and preserve the existing DB!
    owned_name = generate_owned_demo_db_name()
    owned_url = resolve_demo_db_url(owned_name, base_url_override=seeded_pg.database_url)
    created = create_owned_demo_db(owned_url, owned_name)
    assert created is True
    try:
        with pytest.raises(RuntimeError, match="pre-existing"):
            create_owned_demo_db(owned_url, owned_name)
        # drop with created_by_this_run=False MUST preserve the DB!
        drop_owned_demo_db(owned_url, owned_name, created_by_this_run=False)
        with pytest.raises(RuntimeError, match="pre-existing"):
            create_owned_demo_db(owned_url, owned_name)
    finally:
        drop_owned_demo_db(owned_url, owned_name, created_by_this_run=created)


def test_task_owner_recovery_no_dealer_blocker_and_all_pass_allowed(seeded_pg: Settings) -> None:
    """Verify:
    - All-pass approval succeeds even when an outlet has NO assigned active dealer.
    - Failed-rule preview & approval BLOCK when no active outlet dealer exists.
    - Reassigning an outlet dealer revokes the old dealer immediately on task mutations.
    - ADMIN audited POST /tasks/{id}/reassign-owner transfers cleanly with idempotency,
      blocks non-DEALER targets (422), blocks DEALER/AUDITOR callers (403), and lets the new
      active dealer complete proof submission while auditor decides (never submits proof).
    """
    app, aid, (adm, adm_csrf), (aud, aud_csrf), _other, (dlr, dlr_csrf) = _setup_v3_env(seeded_pg)
    create_active_account(seeded_pg, user_id="usr_dealer_new", email="dlr.new@voltra.example", full_name="New Dealer", role="DEALER", password="Password123!")
    dlr_new = TestClient(app)
    dlr_new_csrf = login_client(dlr_new, email="dlr.new@voltra.example", password="Password123!")

    img = _make_img("JPEG", (120, 90), (50, 140, 210))
    detail = aud.get(f"/api/v1/audits/{aid}").json()
    rid = detail["rules"][0]["rule_id"]
    _upload_and_finalize(dlr, dlr_csrf, aid, rid, img, "rec_1")
    cur_rev = dlr.get(f"/api/v1/audits/{aid}").json()["revision"]
    sub = dlr.post(
        f"/api/v1/audits/{aid}/submissions",
        json={"idempotency_key": "sub-rec-1", "submission_type": "initial"},
        headers={**csrf_headers(dlr_csrf), "If-Match": f'"{cur_rev}"', "Idempotency-Key": "sub-rec-1"},
    )
    assert sub.status_code == 202

    # Unassign outlet dealer BEFORE deciding: all-pass MUST stay allowed, fail MUST block!
    eng = build_engine(seeded_pg)
    sf = build_session_factory(eng)
    try:
        with session_scope(sf) as s:
            outlet = s.get(Outlet, "outlet_voltra_s17")
            assert outlet is not None
            outlet.assigned_dealer_user_id = None

        # Decide FAIL -> preview MUST block with ready_for_approval=False & empty eligible_owners
        assert aud.post(
            f"/api/v1/audits/{aid}/rules/{rid}/decision",
            json={"decision_type": "manual_decision", "final_outcome": "fail", "reason": "Defect found"},
            headers=csrf_headers(aud_csrf),
        ).status_code == 200
        prev_blocked = aud.get(f"/api/v1/audits/{aid}/approval-preview").json()
        assert prev_blocked["ready_for_approval"] is False
        assert prev_blocked["eligible_owners"] == []
        assert any("DEALER" in b for b in prev_blocked["blocking_reasons"])
        assert aud.post(
            f"/api/v1/audits/{aid}/complete-review",
            json={"task_specs": [{
                "rule_id": rid,
                "owner_user_id": "usr_aud_c",
                "instruction": "Should fail because auditor cannot own task",
                "proof_requirement": "Daylight photo",
                "severity": "major",
                "due_at": (datetime.now(timezone.utc) + timedelta(days=5)).isoformat(),
            }]},
            headers={**csrf_headers(aud_csrf), "If-Match": f'"{prev_blocked["revision"]}"', "Idempotency-Key": "apr-nodealer"},
        ).status_code == 422

        # Flip to PASS -> all-pass MUST succeed even with NO dealer assigned!
        assert aud.post(
            f"/api/v1/audits/{aid}/rules/{rid}/decision",
            json={"decision_type": "manual_decision", "final_outcome": "pass", "reason": "Actually clear"},
            headers=csrf_headers(aud_csrf),
        ).status_code == 200
        prev_pass = aud.get(f"/api/v1/audits/{aid}/approval-preview").json()
        assert prev_pass["ready_for_approval"] is True
        ok_pass = aud.post(
            f"/api/v1/audits/{aid}/complete-review",
            json={"summary_note": "All pass with no dealer needed"},
            headers={**csrf_headers(aud_csrf), "If-Match": f'"{prev_pass["revision"]}"', "Idempotency-Key": "apr-allpass"},
        )
        assert ok_pass.status_code == 200
        assert ok_pass.json()["status"] == "closed"
        assert ok_pass.json()["task_ids_created"] == []

        # Restore original dealer and test post-approval reassignment recovery on a second v3 audit
        with session_scope(sf) as s:
            outlet = s.get(Outlet, "outlet_voltra_s17")
            assert outlet is not None
            outlet.assigned_dealer_user_id = "usr_dealer_s17"

        aid2 = adm.post(
            "/api/v1/audits",
            json={
                "outlet_id": "outlet_voltra_s17",
                "checklist_id": "chk_retail_compliance",
                "checklist_version": "1.0.0",
                "assigned_auditor_user_id": "usr_aud_c",
                "due_at": (datetime.now(timezone.utc) + timedelta(days=5)).isoformat(),
                "lifecycle_version": "v3",
            },
            headers=csrf_headers(adm_csrf),
        ).json()["audit_id"]
        _upload_and_finalize(dlr, dlr_csrf, aid2, rid, img, "rec_2")
        rev2 = dlr.get(f"/api/v1/audits/{aid2}").json()["revision"]
        assert dlr.post(
            f"/api/v1/audits/{aid2}/submissions",
            json={"idempotency_key": "sub-rec-2", "submission_type": "initial"},
            headers={**csrf_headers(dlr_csrf), "If-Match": f'"{rev2}"', "Idempotency-Key": "sub-rec-2"},
        ).status_code == 202
        assert aud.post(
            f"/api/v1/audits/{aid2}/rules/{rid}/decision",
            json={"decision_type": "manual_decision", "final_outcome": "fail", "reason": "Sign damaged"},
            headers=csrf_headers(aud_csrf),
        ).status_code == 200
        rev2b = aud.get(f"/api/v1/audits/{aid2}").json()["revision"]
        apr2 = aud.post(
            f"/api/v1/audits/{aid2}/complete-review",
            json={"task_specs": [{
                "rule_id": rid,
                "owner_user_id": "usr_dealer_s17",
                "instruction": "Replace damaged sign panel",
                "proof_requirement": "Wide exterior daylight photo",
                "severity": "major",
                "due_at": (datetime.now(timezone.utc) + timedelta(days=5)).isoformat(),
            }]},
            headers={**csrf_headers(aud_csrf), "If-Match": f'"{rev2b}"', "Idempotency-Key": "apr-rec-2"},
        )
        assert apr2.status_code == 200
        tid = apr2.json()["task_ids_created"][0]

        # Auditor CANNOT start or upload proof (403)
        assert aud.post(
            f"/api/v1/tasks/{tid}/start",
            headers={**csrf_headers(aud_csrf), "If-Match": '"1"', "Idempotency-Key": "aud-start-bad"},
        ).status_code == 403
        assert aud.post(
            f"/api/v1/tasks/{tid}/proof-evidence",
            files={"file": ("p.jpg", img, "image/jpeg")},
            headers=csrf_headers(aud_csrf),
        ).status_code == 403

        # Switch outlet dealer from usr_dealer_s17 -> usr_dealer_new
        with session_scope(sf) as s:
            outlet = s.get(Outlet, "outlet_voltra_s17")
            assert outlet is not None
            outlet.assigned_dealer_user_id = "usr_dealer_new"

        # Old dealer is IMMEDIATELY revoked on task start (403)
        assert dlr.post(
            f"/api/v1/tasks/{tid}/start",
            headers={**csrf_headers(dlr_csrf), "If-Match": '"1"', "Idempotency-Key": "old-dlr-start"},
        ).status_code == 403

        # Task read shows owner_eligible=False and eligible_dealer_user_id=usr_dealer_new
        t_view = adm.get(f"/api/v1/tasks/{tid}").json()
        assert t_view["owner_eligible"] is False
        assert t_view["eligible_dealer_user_id"] == "usr_dealer_new"

        # Non-admin (auditor/new dealer) cannot call reassign-owner (403)
        assert aud.post(
            f"/api/v1/tasks/{tid}/reassign-owner",
            json={"owner_user_id": "usr_dealer_new", "reason": "Unauthorized"},
            headers={**csrf_headers(aud_csrf), "If-Match": '"1"', "Idempotency-Key": "rso-aud-403"},
        ).status_code == 403
        assert dlr_new.post(
            f"/api/v1/tasks/{tid}/reassign-owner",
            json={"owner_user_id": "usr_dealer_new", "reason": "Unauthorized"},
            headers={**csrf_headers(dlr_new_csrf), "If-Match": '"1"', "Idempotency-Key": "rso-dlr-403"},
        ).status_code == 403

        # Admin cannot reassign to auditor (422)
        assert adm.post(
            f"/api/v1/tasks/{tid}/reassign-owner",
            json={"owner_user_id": "usr_aud_c", "reason": "Invalid target"},
            headers={**csrf_headers(adm_csrf), "If-Match": '"1"', "Idempotency-Key": "rso-bad-422"},
        ).status_code == 422

        # Admin reassigns validly to usr_dealer_new -> revision=2, replay works, stale 412 fails
        rso = adm.post(
            f"/api/v1/tasks/{tid}/reassign-owner",
            json={"owner_user_id": "usr_dealer_new", "reason": "Outlet dealer changed"},
            headers={**csrf_headers(adm_csrf), "If-Match": '"1"', "Idempotency-Key": "rso-ok-1"},
        )
        assert rso.status_code == 200, rso.text
        assert rso.json()["owner_user_id"] == "usr_dealer_new"
        assert rso.json()["owner_eligible"] is True
        assert rso.json()["revision"] == 2
        replay = adm.post(
            f"/api/v1/tasks/{tid}/reassign-owner",
            json={"owner_user_id": "usr_dealer_new", "reason": "Outlet dealer changed"},
            headers={**csrf_headers(adm_csrf), "If-Match": '"1"', "Idempotency-Key": "rso-ok-1"},
        )
        assert replay.status_code == 200 and replay.headers.get("x-idempotent-replay") == "true"

        # New dealer starts, uploads, and submits proof; auditor accepts to close!
        st = dlr_new.post(
            f"/api/v1/tasks/{tid}/start",
            headers={**csrf_headers(dlr_new_csrf), "If-Match": '"2"', "Idempotency-Key": "new-start-1"},
        )
        assert st.status_code == 200, st.text
        pe = dlr_new.post(
            f"/api/v1/tasks/{tid}/proof-evidence",
            files={"file": ("fresh.jpg", _make_img("JPEG", (120, 90), (20, 200, 80)), "image/jpeg")},
            headers=csrf_headers(dlr_new_csrf),
        )
        assert pe.status_code == 201, pe.text
        ps = dlr_new.post(
            f"/api/v1/tasks/{tid}/proof",
            json={"evidence_ids": [pe.json()["evidence_id"]], "note": "Replaced sign"},
            headers={**csrf_headers(dlr_new_csrf), "If-Match": '"3"', "Idempotency-Key": "new-proof-1"},
        )
        assert ps.status_code == 200, ps.text
        pid = ps.json()["proof_attempts"][0]["proof_id"]
        # Admin CANNOT decide proof (403)
        assert adm.post(
            f"/api/v1/tasks/{tid}/decision",
            json={"proof_id": pid, "decision": "accept", "reason": "Admin forbidden"},
            headers={**csrf_headers(adm_csrf), "If-Match": '"4"', "Idempotency-Key": "adm-dec-403"},
        ).status_code == 403
        # Assigned auditor accepts -> closed!
        acc = aud.post(
            f"/api/v1/tasks/{tid}/decision",
            json={"proof_id": pid, "decision": "accept", "reason": "Verified new sign"},
            headers={**csrf_headers(aud_csrf), "If-Match": '"4"', "Idempotency-Key": "aud-acc-1"},
        )
        assert acc.status_code == 200, acc.text
        assert acc.json()["audit_status"] == "closed"
    finally:
        eng.dispose()
