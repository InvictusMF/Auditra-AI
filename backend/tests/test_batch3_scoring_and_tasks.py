"""Batch 3 scoring math, concurrency/idempotency, multi-batch uploads, EXIF/reuse, E2E 65->85->85->100, and T=0 supersede tests."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from fractions import Fraction
import hashlib
import io

from fastapi.testclient import TestClient
from PIL import Image
import pytest

from auditra.config import Settings
from auditra.db import build_engine, build_session_factory, session_scope
from auditra.main import create_app
from auditra.models import Account, Checklist, ChecklistRule, Company, Outlet, UploadIntent
from auditra.services.scoring import (
    compute_rational_score,
    format_fraction_pct_round_half_up,
    grade_unrounded_percentage,
)
from tests.b2_helpers import create_active_account, csrf_headers, login_client
from tests.pg_helpers import make_image_bytes


def _make_jpeg_with_exif(*, width: int = 120, height: int = 90, color: tuple[int, int, int] = (30, 120, 200)) -> bytes:
    img = Image.new("RGB", (width, height), color)
    exif = Image.Exif()
    exif[0x0112] = 6  # Rotate 90 CW EXIF orientation
    exif[0x010E] = "Sensitive GPS Mock Description"
    buf = io.BytesIO()
    img.save(buf, format="JPEG", exif=exif.tobytes())
    return buf.getvalue()


def test_rational_scoring_rounding_and_grade_before_rounding_invariants() -> None:
    # Half-up exact rounding: 76.5 & 76.55 -> 76.6; 89.96 -> 90.0 display while graded "Good" (< 90 unrounded)
    assert format_fraction_pct_round_half_up(Fraction(765, 10)) == "76.5"
    assert format_fraction_pct_round_half_up(Fraction(1531, 20)) == "76.6"
    f_8996 = Fraction(8996, 100)
    assert grade_unrounded_percentage(f_8996) == "Good"
    assert format_fraction_pct_round_half_up(f_8996) == "90.0"
    assert grade_unrounded_percentage(Fraction(90, 1)) == "Excellent"
    assert grade_unrounded_percentage(Fraction(75, 1)) == "Good"
    assert grade_unrounded_percentage(Fraction(60, 1)) == "Needs improvement"
    assert grade_unrounded_percentage(Fraction(5999, 100)) == "Poor"

    # Canonical 65.0 -> 85.0 -> 85.0 -> 100.0 progression (weights: 13 pass, 4 fail, 3 fail, 5 N/A => T=20)
    s0 = compute_rational_score([(13, "pass", False), (4, "fail", False), (3, "fail", False), (5, "not_applicable", False)])
    assert s0.total_scorable_weight_t == 20
    assert s0.exempt_weight == 5
    assert s0.original_score_display == "65.0"
    assert s0.current_score_display == "65.0"
    assert s0.original_grade == "Needs improvement"

    s1 = compute_rational_score([(13, "pass", False), (4, "fail", True), (3, "fail", False), (5, "not_applicable", False)])
    assert s1.original_score_display == "65.0"
    assert s1.current_score_display == "85.0"
    assert s1.current_grade == "Good"

    s2 = compute_rational_score([(13, "pass", False), (4, "fail", True), (3, "fail", True), (5, "not_applicable", False)])
    assert s2.original_score_display == "65.0"
    assert s2.current_score_display == "100.0"
    assert s2.current_grade == "Excellent"

    # T=0 unscorable
    s_zero = compute_rational_score([(5, "not_applicable", False), (10, "not_applicable", False)])
    assert s_zero.is_unscorable is True
    assert s_zero.total_scorable_weight_t == 0
    assert s_zero.original_score_display is None
    assert s_zero.original_grade is None


def test_e2e_v3_multibatch_uploads_privacy_scoring_tasks_concurrency_and_supersede(
    seeded_pg: Settings,
) -> None:
    engine = build_engine(seeded_pg)
    try:
        with session_scope(build_session_factory(engine)) as s:
            # Published v3 checklist with weights 13, 4, 3, 5 (canonical 65 -> 85 -> 100)
            s.add(Checklist(checklist_id="chk_b3_e2e", version="1.0.0", title="B3 E2E", status="published", source_kind="manual"))
            s.flush()
            rules_spec = [
                ("r_pass13", 13, "major", False, "visual_only", 1),
                ("r_fail4", 4, "critical", False, "visual_only", 2),
                ("r_fail3", 3, "major", False, "visual_only", 3),
                ("r_na5", 5, "minor", True, "visual_only", 4),
            ]
            for rid, w, sev, na_ok, mode, order in rules_spec:
                s.add(
                    ChecklistRule(
                        checklist_id="chk_b3_e2e",
                        version="1.0.0",
                        rule_id=rid,
                        title=f"Rule {rid}",
                        category="showroom",
                        criterion=f"Verify {rid}",
                        required_view=f"View {rid}",
                        weight=w,
                        severity=sev,
                        na_eligible=na_ok,
                        verification_mode=mode,
                        answer_type_status="confirmed",
                        display_order=order,
                    )
                )
            # Also publish an all-NA checklist for T=0 supersede test
            s.add(Checklist(checklist_id="chk_b3_all_na", version="1.0.0", title="All NA", status="published", source_kind="manual"))
            s.flush()
            s.add(
                ChecklistRule(
                    checklist_id="chk_b3_all_na",
                    version="1.0.0",
                    rule_id="r_only_na",
                    title="Only NA Rule",
                    category="showroom",
                    criterion="Crit NA",
                    required_view="View NA",
                    weight=5,
                    severity="minor",
                    na_eligible=True,
                    verification_mode="manual_only",
                    answer_type_status="confirmed",
                    display_order=1,
                )
            )
    finally:
        engine.dispose()

    create_active_account(seeded_pg, user_id="usr_b3_adm", email="adm.b3@voltra.example", full_name="B3 Admin", role="ADMIN", password="Password123!")
    create_active_account(seeded_pg, user_id="usr_auditor_01", email="aud.b3@voltra.example", full_name="Rohan Kulkarni", role="AUDITOR", password="Password123!")
    create_active_account(seeded_pg, user_id="usr_dealer_s17", email="dlr.b3@voltra.example", full_name="S17 Dealer", role="DEALER", password="Password123!")

    app = create_app(seeded_pg)
    adm = TestClient(app)
    aud = TestClient(app)
    dlr = TestClient(app)
    adm_csrf = login_client(adm, email="adm.b3@voltra.example", password="Password123!")
    aud_csrf = login_client(aud, email="aud.b3@voltra.example", password="Password123!")
    dlr_csrf = login_client(dlr, email="dlr.b3@voltra.example", password="Password123!")

    due = (datetime.now(timezone.utc) + timedelta(days=5)).isoformat()
    created = adm.post(
        "/api/v1/audits",
        json={
            "outlet_id": "outlet_voltra_s17",
            "checklist_id": "chk_b3_e2e",
            "checklist_version": "1.0.0",
            "assigned_auditor_user_id": "usr_auditor_01",
            "due_at": due,
            "lifecycle_version": "v3",
        },
        headers=csrf_headers(adm_csrf),
    )
    assert created.status_code == 201
    audit_id = created.json()["audit_id"]
    assert created.json()["lifecycle_version"] == "v3"
    assert created.json()["revision"] == 1

    # Consent advances revision 1 -> 2
    c_resp = dlr.post(
        f"/api/v1/audits/{audit_id}/consent",
        json={"decision": "granted", "consent_version": "v1.0"},
        headers={**csrf_headers(dlr_csrf), "If-Match": '"1"', "Idempotency-Key": "cns_1"},
    )
    assert c_resp.status_code == 201
    assert c_resp.json()["audit_revision"] == 2
    assert dlr.get(f"/api/v1/audits/{audit_id}/capture-plan").json()["consent_status"] == "granted"

    # Batch 1: verify 20-image batch limit (20 OK, 21st rejected 409 BATCH_IMAGE_LIMIT_EXCEEDED) & Batch 2 (>20 total OK!)
    b1 = dlr.post(f"/api/v1/audits/{audit_id}/upload-batches", json={"purpose": "submission"}, headers=csrf_headers(dlr_csrf)).json()
    b1_id = b1["batch_id"]
    b1_rev = b1["revision"]

    img_exif = _make_jpeg_with_exif(width=120, height=90, color=(40, 140, 220))
    sha_exif = hashlib.sha256(img_exif).hexdigest()

    # Exact byte limit boundary check on intent creation (10,485,760 valid vs 10,485,761 -> 422 Pydantic)
    assert (
        dlr.post(
            f"/api/v1/audits/{audit_id}/upload-intents",
            json={
                "batch_id": b1_id,
                "batch_revision": b1_rev,
                "rule_id": "r_pass13",
                "upload_mode": "local_multipart",
                "declared_media_type": "image/jpeg",
                "declared_byte_size": 10_485_761,
                "declared_sha256_hex": sha_exif,
            },
            headers={**csrf_headers(dlr_csrf), "Idempotency-Key": "over_limit"},
        ).status_code
        == 422
    )

    ev_ids_by_rule: dict[str, str] = {}
    target_rules = ["r_pass13", "r_fail4", "r_fail3", "r_na5"]
    for idx in range(20):
        rid = target_rules[idx % len(target_rules)]
        img_bytes = _make_jpeg_with_exif(width=100 + idx, height=80, color=((idx * 11) % 250, 90, 180))
        sha_hex = hashlib.sha256(img_bytes).hexdigest()
        intent_r = dlr.post(
            f"/api/v1/audits/{audit_id}/upload-intents",
            json={
                "batch_id": b1_id,
                "batch_revision": b1_rev,
                "rule_id": rid,
                "upload_mode": "local_multipart",
                "declared_media_type": "image/jpeg",
                "declared_byte_size": len(img_bytes),
                "declared_sha256_hex": sha_hex,
            },
            headers={**csrf_headers(dlr_csrf), "Idempotency-Key": f"int_b1_{idx}"},
        )
        assert intent_r.status_code == 201
        b1_rev = intent_r.json()["batch_revision"]
        intent_id = intent_r.json()["intent_id"]
        fin = dlr.post(
            f"/api/v1/audits/{audit_id}/upload-intents/{intent_id}/finalize",
            files={"file": (f"p_{idx}.jpg", img_bytes, "image/jpeg")},
            headers={**csrf_headers(dlr_csrf), "Idempotency-Key": f"fin_b1_{idx}"},
        )
        assert fin.status_code == 201
        b1_rev += 1
        ev_ids_by_rule.setdefault(rid, fin.json()["evidence_id"])

    # Verify batch retrieval route works & 21st intent in Batch 1 fails 409 BATCH_IMAGE_LIMIT_EXCEEDED
    assert dlr.get(f"/api/v1/audits/{audit_id}/upload-batches/{b1_id}").json()["committed_count"] == 20
    lim = dlr.post(
        f"/api/v1/audits/{audit_id}/upload-intents",
        json={
            "batch_id": b1_id,
            "batch_revision": b1_rev,
            "rule_id": "r_pass13",
            "upload_mode": "local_multipart",
            "declared_media_type": "image/jpeg",
            "declared_byte_size": len(img_exif),
            "declared_sha256_hex": sha_exif,
        },
        headers={**csrf_headers(dlr_csrf), "Idempotency-Key": "int_b1_21"},
    )
    assert lim.status_code == 409
    assert lim.json()["error"]["code"] == "BATCH_IMAGE_LIMIT_EXCEEDED"

    # Batch 2: 21st+ unique image under same logical submission succeeds! Also test intent expiry & safe renewal
    b2 = dlr.post(f"/api/v1/audits/{audit_id}/upload-batches", json={"purpose": "submission"}, headers=csrf_headers(dlr_csrf)).json()
    b2_id, b2_rev = b2["batch_id"], b2["revision"]
    int_exp = dlr.post(
        f"/api/v1/audits/{audit_id}/upload-intents",
        json={
            "batch_id": b2_id,
            "batch_revision": b2_rev,
            "rule_id": "r_pass13",
            "upload_mode": "direct_put",
            "declared_media_type": "image/jpeg",
            "declared_byte_size": len(img_exif),
            "declared_sha256_hex": sha_exif,
        },
        headers={**csrf_headers(dlr_csrf), "Idempotency-Key": "int_b2_exp"},
    )
    assert int_exp.status_code == 201
    exp_intent_id = int_exp.json()["intent_id"]
    b2_rev = int_exp.json()["batch_revision"]
    # Expire intent in DB, assert 410 on finalize, then renew safely with supersedes_intent_id
    eng2 = build_engine(seeded_pg)
    try:
        with session_scope(build_session_factory(eng2)) as s:
            ui = s.get(UploadIntent, exp_intent_id)
            assert ui is not None
            ui.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    finally:
        eng2.dispose()
    assert (
        dlr.post(
            f"/api/v1/audits/{audit_id}/upload-intents/{exp_intent_id}/finalize",
            files={"file": ("exp.jpg", img_exif, "image/jpeg")},
            headers={**csrf_headers(dlr_csrf), "Idempotency-Key": "fin_exp"},
        ).status_code
        == 410
    )
    renew = dlr.post(
        f"/api/v1/audits/{audit_id}/upload-intents",
        json={
            "batch_id": b2_id,
            "batch_revision": b2_rev,
            "rule_id": "r_pass13",
            "upload_mode": "local_multipart",
            "declared_media_type": "image/jpeg",
            "declared_byte_size": len(img_exif),
            "declared_sha256_hex": sha_exif,
            "supersedes_intent_id": exp_intent_id,
        },
        headers={**csrf_headers(dlr_csrf), "Idempotency-Key": "int_b2_renew"},
    )
    assert renew.status_code == 201
    fin_21 = dlr.post(
        f"/api/v1/audits/{audit_id}/upload-intents/{renew.json()['intent_id']}/finalize",
        files={"file": ("exif.jpg", img_exif, "image/jpeg")},
        headers={**csrf_headers(dlr_csrf), "Idempotency-Key": "fin_21"},
    )
    assert fin_21.status_code == 201

    # Verify EXIF stripped on derived image & exact cross-rule reuse flagged (same image uploaded to r_fail4)
    b3 = dlr.post(f"/api/v1/audits/{audit_id}/upload-batches", json={"purpose": "submission"}, headers=csrf_headers(dlr_csrf)).json()
    int_dup = dlr.post(
        f"/api/v1/audits/{audit_id}/upload-intents",
        json={
            "batch_id": b3["batch_id"],
            "batch_revision": b3["revision"],
            "rule_id": "r_fail4",
            "upload_mode": "local_multipart",
            "declared_media_type": "image/jpeg",
            "declared_byte_size": len(img_exif),
            "declared_sha256_hex": sha_exif,
        },
        headers={**csrf_headers(dlr_csrf), "Idempotency-Key": "int_dup_cross"},
    ).json()
    fin_dup = dlr.post(
        f"/api/v1/audits/{audit_id}/upload-intents/{int_dup['intent_id']}/finalize",
        files={"file": ("dup.jpg", img_exif, "image/jpeg")},
        headers={**csrf_headers(dlr_csrf), "Idempotency-Key": "fin_dup"},
    )
    assert fin_dup.status_code == 201
    reuse_list = aud.get(f"/api/v1/audits/{audit_id}/reuse-candidates").json()
    assert len(reuse_list) >= 1
    assert dlr.get(f"/api/v1/audits/{audit_id}/reuse-candidates").status_code == 403

    # Verify EXIF stripped on stored privacy derivation JPEG
    eng3 = build_engine(seeded_pg)
    try:
        with build_session_factory(eng3)() as s:
            from auditra.models import Evidence
            ev_row = s.get(Evidence, fin_21.json()["evidence_id"])
            assert ev_row is not None and ev_row.exif_orientation == 6
            assert ev_row.derived_privacy_key is not None
            derived_path = seeded_pg.resolve_evidence_storage_dir() / ev_row.derived_privacy_key
            with Image.open(derived_path) as d_img:
                assert len(d_img.getexif()) == 0
                assert d_img.size == (90, 120)  # rotated upright!
    finally:
        eng3.dispose()

    # Submit v3 audit with >20 images total! Save N/A request on r_na5 via PUT /draft first.
    draft_state = dlr.get(f"/api/v1/audits/{audit_id}/draft").json()
    put_d = dlr.put(
        f"/api/v1/audits/{audit_id}/draft",
        json={
            "rule_evidence_map": draft_state["rule_evidence_map"],
            "na_requests": [{"rule_id": "r_na5", "reason": "Equipment exempted on this showroom."}],
        },
        headers=csrf_headers(dlr_csrf),
    )
    assert put_d.status_code == 200
    sub_resp = dlr.post(
        f"/api/v1/audits/{audit_id}/submissions",
        json={"submission_type": "initial", "idempotency_key": "sub_v3_1"},
        headers={**csrf_headers(dlr_csrf), "If-Match": '"2"'},
    )
    assert sub_resp.status_code == 202
    assert sub_resp.headers.get("etag") == '"3"'

    # Record human decisions: r_pass13=pass, r_fail4=fail, r_fail3=fail, r_na5=not_applicable
    for rid, dtype, outc in (
        ("r_pass13", "manual_decision", "pass"),
        ("r_fail4", "manual_decision", "fail"),
        ("r_fail3", "manual_decision", "fail"),
        ("r_na5", "accept_na", "not_applicable"),
    ):
        d = aud.post(
            f"/api/v1/audits/{audit_id}/rules/{rid}/decision",
            json={"decision_type": dtype, "final_outcome": outc, "reason": f"Human check {rid}"},
            headers=csrf_headers(aud_csrf),
        )
        assert d.status_code == 200

    # Approval preview + read-only simulation
    prev_dto = aud.get(f"/api/v1/audits/{audit_id}/approval-preview").json()
    assert prev_dto["ready_for_approval"] is True
    assert prev_dto["score_preview"]["original_score_display"] == "65.0"
    assert prev_dto["open_task_count"] == 2

    sim = aud.post(
        f"/api/v1/audits/{audit_id}/simulate-score",
        json={"overrides": [{"rule_id": "r_fail4", "simulated_outcome": "pass"}]},
        headers=csrf_headers(aud_csrf),
    ).json()
    assert sim["read_only"] is True
    assert sim["baseline_score"]["original_score_display"] == "65.0"
    assert sim["simulated_score"]["current_score_display"] == "85.0"

    # Supersede blocked on scorable audit (409 AUDIT_IS_SCORABLE)
    assert (
        adm.post(
            f"/api/v1/audits/{audit_id}/supersede",
            json={"reason": "Should fail because scorable", "new_due_at": (datetime.now(timezone.utc) + timedelta(days=10)).isoformat()},
            headers={**csrf_headers(adm_csrf), "If-Match": '"3"', "Idempotency-Key": "sup_bad"},
        ).status_code
        == 409
    )

    due_5d = (datetime.now(timezone.utc) + timedelta(days=5)).replace(microsecond=0).isoformat()
    v3_task_specs = [
        {
            "rule_id": "r_fail4",
            "owner_user_id": "usr_dealer_s17",
            "instruction": "Remediate rule r_fail4 non-compliance.",
            "proof_requirement": "Upload fresh wide-angle daylight photo.",
            "severity": "critical",
            "due_at": due_5d,
        },
        {
            "rule_id": "r_fail3",
            "owner_user_id": "usr_dealer_s17",
            "instruction": "Remediate rule r_fail3 non-compliance.",
            "proof_requirement": "Upload fresh close-up glare-free photo.",
            "severity": "major",
            "due_at": due_5d,
        },
    ]
    # Complete baseline approval: 422 missing header, 412 stale rev, 200 success -> revision=4 -> exact replay even at rev=4!
    assert (
        aud.post(
            f"/api/v1/audits/{audit_id}/complete-review",
            json={"summary_note": "Baseline ok", "task_specs": v3_task_specs},
            headers={**csrf_headers(aud_csrf), "Idempotency-Key": "app_v3_1"},
        ).status_code
        == 422
    )
    assert (
        aud.post(
            f"/api/v1/audits/{audit_id}/complete-review",
            json={"summary_note": "Baseline ok", "task_specs": v3_task_specs},
            headers={**csrf_headers(aud_csrf), "If-Match": '"2"', "Idempotency-Key": "app_v3_1"},
        ).status_code
        == 412
    )
    approved = aud.post(
        f"/api/v1/audits/{audit_id}/complete-review",
        json={"summary_note": "Baseline ok", "task_specs": v3_task_specs},
        headers={**csrf_headers(aud_csrf), "If-Match": '"3"', "Idempotency-Key": "app_v3_1"},
    )
    assert approved.status_code == 200
    app_body = approved.json()
    assert app_body["status"] == "correction_open"
    assert app_body["score"]["original_score_display"] == "65.0"
    assert len(app_body["task_ids_created"]) == 2

    # Replay with SAME original stale If-Match='"3"' still replays exact original body + X-Idempotent-Replay: true!
    replay = aud.post(
        f"/api/v1/audits/{audit_id}/complete-review",
        json={"summary_note": "Baseline ok", "task_specs": v3_task_specs},
        headers={**csrf_headers(aud_csrf), "If-Match": '"3"', "Idempotency-Key": "app_v3_1"},
    )
    assert replay.status_code == 200
    assert replay.headers.get("x-idempotent-replay") == "true"
    assert replay.json() == app_body

    # Mutated payload with same Idempotency-Key fails 409 IDEMPOTENCY_CONFLICT
    conflict = aud.post(
        f"/api/v1/audits/{audit_id}/complete-review",
        json={"summary_note": "Changed payload", "task_specs": v3_task_specs},
        headers={**csrf_headers(aud_csrf), "If-Match": '"4"', "Idempotency-Key": "app_v3_1"},
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"

    # Corrective Tasks lifecycle: 65.0 -> 85.0 -> (reject -> 85.0) -> (accept #2 -> 100.0 & closed)
    tasks = dlr.get(f"/api/v1/tasks?audit_id={audit_id}").json()
    t_by_rule = {t["rule_id"]: t for t in tasks}
    t4 = t_by_rule["r_fail4"]
    t3 = t_by_rule["r_fail3"]

    # Reject reusing original submission photo as corrective proof -> 422 INVALID_PROOF_EVIDENCE
    bad_proof = dlr.post(
        f"/api/v1/tasks/{t4['task_id']}/proof",
        json={"evidence_ids": [ev_ids_by_rule["r_fail4"]], "note": "old photo"},
        headers={**csrf_headers(dlr_csrf), "If-Match": '"1"', "Idempotency-Key": "bad_old_p"},
    )
    assert bad_proof.status_code == 422
    assert bad_proof.json()["error"]["code"] == "INVALID_PROOF_EVIDENCE"

    # Upload fresh proof-evidence for t4 & accept -> 85.0
    p4_img = make_image_bytes("JPEG")
    up4 = dlr.post(
        f"/api/v1/tasks/{t4['task_id']}/proof-evidence",
        files={"file": ("fix4.jpg", p4_img, "image/jpeg")},
        headers=csrf_headers(dlr_csrf),
    ).json()
    sub_p4 = dlr.post(
        f"/api/v1/tasks/{t4['task_id']}/proof",
        json={"evidence_ids": [up4["evidence_id"]], "note": "Fixed wire"},
        headers={**csrf_headers(dlr_csrf), "If-Match": '"1"', "Idempotency-Key": "sub_p4"},
    ).json()
    p4_id = sub_p4["proof_attempts"][0]["proof_id"]
    dec4 = aud.post(
        f"/api/v1/tasks/{t4['task_id']}/decision",
        json={"proof_id": p4_id, "decision": "accept", "reason": "Verified compliant"},
        headers={**csrf_headers(aud_csrf), "If-Match": f'"{sub_p4["revision"]}"', "Idempotency-Key": "dec_p4"},
    ).json()
    assert dec4["score"]["current_score_display"] == "85.0"
    assert dec4["audit_status"] == "correction_open"
    assert dec4["task"]["status"] == "resolved"

    # Further decision on resolved task fails 409 TASK_ALREADY_RESOLVED
    assert (
        aud.post(
            f"/api/v1/tasks/{t4['task_id']}/decision",
            json={"proof_id": p4_id, "decision": "accept", "reason": "double"},
            headers={**csrf_headers(aud_csrf), "If-Match": f'"{dec4["task"]["revision"]}"', "Idempotency-Key": "dec_p4_2"},
        ).status_code
        == 409
    )

    # Task t3: start -> upload -> reject (85.0, task -> in_progress) -> upload attempt #2 -> reject stale proof -> accept -> 100.0 & closed!
    st3 = dlr.post(
        f"/api/v1/tasks/{t3['task_id']}/start",
        headers={**csrf_headers(dlr_csrf), "If-Match": '"1"', "Idempotency-Key": "start_t3"},
    ).json()
    up3_a = dlr.post(f"/api/v1/tasks/{t3['task_id']}/proof-evidence", files={"file": ("f3a.jpg", make_image_bytes("JPEG"), "image/jpeg")}, headers=csrf_headers(dlr_csrf)).json()
    p3_a = dlr.post(
        f"/api/v1/tasks/{t3['task_id']}/proof",
        json={"evidence_ids": [up3_a["evidence_id"]]},
        headers={**csrf_headers(dlr_csrf), "If-Match": f'"{st3["revision"]}"', "Idempotency-Key": "p3a"},
    ).json()
    p3a_id = p3_a["proof_attempts"][0]["proof_id"]
    dec3_rej = aud.post(
        f"/api/v1/tasks/{t3['task_id']}/decision",
        json={"proof_id": p3a_id, "decision": "reject", "reason": "Glare obscures zone"},
        headers={**csrf_headers(aud_csrf), "If-Match": f'"{p3_a["revision"]}"', "Idempotency-Key": "dec_3a"},
    ).json()
    assert dec3_rej["task"]["status"] == "in_progress"
    assert dec3_rej["score"]["current_score_display"] == "85.0"

    up3_b = dlr.post(f"/api/v1/tasks/{t3['task_id']}/proof-evidence", files={"file": ("f3b.jpg", make_image_bytes("JPEG"), "image/jpeg")}, headers=csrf_headers(dlr_csrf)).json()
    p3_b = dlr.post(
        f"/api/v1/tasks/{t3['task_id']}/proof",
        json={"evidence_ids": [up3_b["evidence_id"]]},
        headers={**csrf_headers(dlr_csrf), "If-Match": f'"{dec3_rej["task"]["revision"]}"', "Idempotency-Key": "p3b"},
    ).json()
    p3b_id = [a["proof_id"] for a in p3_b["proof_attempts"] if a["status"] == "pending_verification"][0]

    # Stale proof_id from rejected attempt fails 409 STALE_PROOF_TARGET
    stale_tgt = aud.post(
        f"/api/v1/tasks/{t3['task_id']}/decision",
        json={"proof_id": p3a_id, "decision": "accept", "reason": "wrong id"},
        headers={**csrf_headers(aud_csrf), "If-Match": f'"{p3_b["revision"]}"', "Idempotency-Key": "dec_stale_tgt"},
    )
    assert stale_tgt.status_code == 409
    assert stale_tgt.json()["error"]["code"] == "STALE_PROOF_TARGET"

    dec3_acc = aud.post(
        f"/api/v1/tasks/{t3['task_id']}/decision",
        json={"proof_id": p3b_id, "decision": "accept", "reason": "Clean fix verified"},
        headers={**csrf_headers(aud_csrf), "If-Match": f'"{p3_b["revision"]}"', "Idempotency-Key": "dec_3b"},
    ).json()
    assert dec3_acc["score"]["original_score_display"] == "65.0"
    assert dec3_acc["score"]["current_score_display"] == "100.0"
    assert dec3_acc["score"]["current_grade"] == "Excellent"
    assert dec3_acc["audit_status"] == "closed"

    # Separate T=0 unscorable audit: complete-review -> 409 UNSCORABLE_AUDIT, supersede -> 200 replacement audit
    a_na = adm.post(
        "/api/v1/audits",
        json={
            "outlet_id": "outlet_voltra_s17",
            "checklist_id": "chk_b3_all_na",
            "checklist_version": "1.0.0",
            "assigned_auditor_user_id": "usr_auditor_01",
            "due_at": due,
            "lifecycle_version": "v3",
        },
        headers=csrf_headers(adm_csrf),
    ).json()
    na_aid = a_na["audit_id"]
    dlr.put(
        f"/api/v1/audits/{na_aid}/draft",
        json={"rule_evidence_map": {}, "na_requests": [{"rule_id": "r_only_na", "reason": "Facility permanently decommissioned"}]},
        headers=csrf_headers(dlr_csrf),
    )
    dlr.post(f"/api/v1/audits/{na_aid}/submissions", json={"submission_type": "initial", "idempotency_key": "sub_na"}, headers={**csrf_headers(dlr_csrf), "If-Match": '"1"'})
    aud.post(f"/api/v1/audits/{na_aid}/rules/r_only_na/decision", json={"decision_type": "accept_na", "final_outcome": "not_applicable", "reason": "Verified closed bay"}, headers=csrf_headers(aud_csrf))
    unsc = aud.post(f"/api/v1/audits/{na_aid}/complete-review", json={}, headers={**csrf_headers(aud_csrf), "If-Match": '"2"', "Idempotency-Key": "unsc_1"})
    assert unsc.status_code == 409
    assert unsc.json()["error"]["code"] == "UNSCORABLE_AUDIT"

    sup = adm.post(
        f"/api/v1/audits/{na_aid}/supersede",
        json={"reason": "All rules N/A; re-assign under updated checklist", "new_due_at": (datetime.now(timezone.utc) + timedelta(days=14)).isoformat()},
        headers={**csrf_headers(adm_csrf), "If-Match": '"2"', "Idempotency-Key": "sup_na_ok"},
    )
    assert sup.status_code == 200
    assert sup.json()["replacement_status"] == "assigned"
    assert dlr.get(f"/api/v1/audits/{na_aid}").json()["status"] == "superseded"
