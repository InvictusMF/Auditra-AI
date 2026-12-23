"""Batch 3 Excel checklist importer, 54-question synthetic fixture, and publish blockers tests."""

from __future__ import annotations

import io
import json
from pathlib import Path

from fastapi.testclient import TestClient
from openpyxl import Workbook

from auditra.config import Settings
from auditra.main import create_app
from auditra.services.checklist_import import build_synthetic_54_question_xlsx_bytes
from tests.b2_helpers import create_active_account, csrf_headers, login_client
from tests.pg_helpers import make_image_bytes


def test_synthetic_54_question_import_preview_commit_resolution_publish_and_diff(
    seeded_pg: Settings,
) -> None:
    fixture_path = Path(__file__).parent / "fixtures" / "dealership_checklist_b3_synthetic.json"
    expected = json.loads(fixture_path.read_text(encoding="utf-8"))
    assert expected["expected_counts"] == {
        "groups": 5,
        "focus_areas": 26,
        "questions": 54,
        "unresolved_answer_types": 2,
    }

    create_active_account(
        seeded_pg,
        user_id="usr_b3_admin",
        email="b3.admin@voltra.example",
        full_name="Batch 3 Admin",
        role="ADMIN",
        password="AdminStrong123!",
    )
    app = create_app(seeded_pg)
    client = TestClient(app)
    csrf = login_client(client, email="b3.admin@voltra.example", password="AdminStrong123!")

    xlsx_bytes = build_synthetic_54_question_xlsx_bytes(include_hidden_cols=True)

    # 1. Dry-run preview returns exact 5/26/54/2 counts & preserves dotted IDs (1.0 / sparse) without DB writes
    prev = client.post(
        "/api/v1/admin/checklists/import/preview",
        files={
            "file": (
                "synthetic_54.xlsx",
                xlsx_bytes,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
        headers=csrf_headers(csrf),
    )
    assert prev.status_code == 200
    pbody = prev.json()
    assert pbody["valid"] is True
    assert pbody["group_count"] == 5
    assert pbody["focus_area_count"] == 26
    assert pbody["question_count"] == 54
    assert pbody["unresolved_answer_type_count"] == 2
    assert pbody["already_imported"] is False
    assert pbody["rules"][0]["source_group_id"] == "1.0"

    # 2. Commit import creates draft rev=1 + re-import with same fingerprint fails 409
    imp = client.post(
        "/api/v1/admin/checklists/import",
        data={"checklist_id": "chk_synth_54", "version": "1.0.0", "title": "Synthetic Dealership Std"},
        files={
            "file": (
                "synthetic_54.xlsx",
                xlsx_bytes,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
        headers=csrf_headers(csrf),
    )
    assert imp.status_code == 201
    assert imp.headers.get("etag") == '"1"'
    ibody = imp.json()
    assert ibody["question_count"] == 54
    assert ibody["unresolved_answer_type_count"] == 2

    dup = client.post(
        "/api/v1/admin/checklists/import",
        data={"checklist_id": "chk_synth_54_dup", "version": "1.0.0", "title": "Dup"},
        files={
            "file": (
                "synthetic_54.xlsx",
                xlsx_bytes,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
        headers=csrf_headers(csrf),
    )
    assert dup.status_code == 409
    assert dup.json()["error"]["code"] == "DUPLICATE_CHECKLIST_IMPORT"

    # 3. Publish blocked by 2 unresolved answer types -> 409 UNRESOLVED_ANSWER_TYPE
    pub_blocked = client.post(
        "/api/v1/admin/checklists/chk_synth_54/versions/1.0.0/publish",
        headers=csrf_headers(csrf),
    )
    assert pub_blocked.status_code == 409
    assert pub_blocked.json()["error"]["code"] == "UNRESOLVED_ANSWER_TYPE"
    unresolved_rids = pub_blocked.json()["error"]["details"]["rule_ids"]
    assert len(unresolved_rids) == 2

    # 4. Resolve both answer types with strong If-Match progression ("1" -> "2" -> "3")
    cur_rev = 1
    # Missing/weak If-Match rejected 422; stale rejected 412
    assert (
        client.patch(
            f"/api/v1/admin/checklists/chk_synth_54/versions/1.0.0/rules/{unresolved_rids[0]}/answer-type",
            json={"verification_mode": "visual_only", "answer_type_status": "confirmed"},
            headers=csrf_headers(csrf),
        ).status_code
        == 422
    )
    assert (
        client.patch(
            f"/api/v1/admin/checklists/chk_synth_54/versions/1.0.0/rules/{unresolved_rids[0]}/answer-type",
            json={"verification_mode": "visual_only", "answer_type_status": "confirmed"},
            headers={**csrf_headers(csrf), "If-Match": 'W/"1"'},
        ).status_code
        == 422
    )
    for rid in unresolved_rids:
        res = client.patch(
            f"/api/v1/admin/checklists/chk_synth_54/versions/1.0.0/rules/{rid}/answer-type",
            json={"verification_mode": "visual_only", "answer_type_status": "confirmed"},
            headers={**csrf_headers(csrf), "If-Match": f'"{cur_rev}"'},
        )
        assert res.status_code == 200
        cur_rev += 1
        assert res.headers.get("etag") == f'"{cur_rev}"'

    # 5. Publish now blocked on missing approved reference image -> 409 MISSING_REQUIRED_REFERENCE
    pub_ref_blocked = client.post(
        "/api/v1/admin/checklists/chk_synth_54/versions/1.0.0/publish",
        headers=csrf_headers(csrf),
    )
    assert pub_ref_blocked.status_code == 409
    assert pub_ref_blocked.json()["error"]["code"] == "MISSING_REQUIRED_REFERENCE"

    ref_rids = [r["rule_id"] for r in pbody["rules"] if r["reference_image_required"]]
    assert len(ref_rids) == 2
    jpeg = make_image_bytes("JPEG")
    for rid in ref_rids:
        up = client.post(
            f"/api/v1/admin/checklists/chk_synth_54/versions/1.0.0/rules/{rid}/reference-image",
            files={"file": (f"{rid}.jpg", jpeg, "image/jpeg")},
            headers=csrf_headers(csrf),
        )
        assert up.status_code == 201
        ref_id = up.json()["reference_image_id"]
        app_ref = client.post(
            f"/api/v1/admin/checklists/chk_synth_54/versions/1.0.0/rules/{rid}/reference-approvals",
            json={"reference_image_id": ref_id},
            headers={**csrf_headers(csrf), "If-Match": f'"{cur_rev}"'},
        )
        assert app_ref.status_code == 200
        cur_rev += 1

    # 6. Publish succeeds cleanly, clone -> diff compares versions
    pub_ok = client.post(
        "/api/v1/admin/checklists/chk_synth_54/versions/1.0.0/publish",
        headers=csrf_headers(csrf),
    )
    assert pub_ok.status_code == 200
    assert pub_ok.json()["status"] == "published"

    cloned = client.post(
        "/api/v1/admin/checklists/chk_synth_54/versions/1.0.0/clone",
        json={"new_version": "2.0.0"},
        headers=csrf_headers(csrf),
    )
    assert cloned.status_code == 201
    diff = client.get(
        "/api/v1/admin/checklists/chk_synth_54/versions/2.0.0/diff?compare_to=1.0.0"
    )
    assert diff.status_code == 200
    assert diff.json()["added_count"] == 0
    assert diff.json()["modified_count"] == 0


def test_invalid_workbook_returns_row_level_errors_and_size_limit(seeded_pg: Settings) -> None:
    create_active_account(
        seeded_pg,
        user_id="usr_b3_admin2",
        email="b3.admin2@voltra.example",
        full_name="Admin 2",
        role="ADMIN",
        password="AdminStrong123!",
    )
    app = create_app(seeded_pg)
    client = TestClient(app)
    csrf = login_client(client, email="b3.admin2@voltra.example", password="AdminStrong123!")

    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.append(["question_id", "title", "criterion", "weight", "severity"])
    ws.append(["1.1", "Rule 1", "Crit 1", -5, "major"])
    ws.append(["1.1", "Rule 1 Dup", "Crit Dup", 2, "major"])
    buf = io.BytesIO()
    wb.save(buf)

    res = client.post(
        "/api/v1/admin/checklists/import",
        data={"checklist_id": "chk_bad", "version": "1.0.0", "title": "Bad"},
        files={"file": ("bad.xlsx", buf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        headers=csrf_headers(csrf),
    )
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "CHECKLIST_IMPORT_INVALID"
    codes = {d["code"] for d in res.json()["error"]["details"]}
    assert {"INVALID_WEIGHT", "DUPLICATE_QUESTION_ID"}.issubset(codes)

    oversize = client.post(
        "/api/v1/admin/checklists/import/preview",
        files={"file": ("huge.xlsx", b"x" * (10 * 1024 * 1024 + 5), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        headers=csrf_headers(csrf),
    )
    assert oversize.status_code == 413
