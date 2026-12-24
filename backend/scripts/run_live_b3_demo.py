"""Repeatable, isolated local live E2E orchestrator for Auditra AI Batch 3.

Safety guarantees:
- Allocates a UNIQUE per-run database name ending in `_test` (never touches `auditra_dev` or
  any pre-existing database, and refuses collisions instead of dropping existing DBs).
- Refuses non-loopback PostgreSQL hosts.
- Only drops a database demonstrably created by THIS run (tracked by `created_db=True`).
- Forces offline provider mode (`AUDITRA_GEMINI_API_KEY=""`), disables auto-dispatch and
  dev-header auth, and runs against dedicated temp storage on localhost ports only.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.request import urlopen
from uuid import uuid4

from alembic import command
from alembic.config import Config
from PIL import Image
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
WEB_DIR = REPO_ROOT / "apps" / "web"
if str(BACKEND_DIR / "src") not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR / "src"))

from auditra.config import Settings, get_settings
from auditra.db import build_engine, build_session_factory, session_scope
from auditra.models import (
    Account,
    Audit,
    AuditBaseline,
    AuditBaselineItem,
    AuditRule,
    Checklist,
    ChecklistRule,
    Company,
    CorrectiveTask,
    Evidence,
    Outlet,
    PrivacyConsent,
)
from auditra.services.auth import hash_password
from auditra.services.checklist_import import build_synthetic_54_question_xlsx_bytes
from auditra.services.privacy_pipeline import process_evidence_privacy_derivation
from auditra.services.storage import LocalEvidenceStorage

_SAFE_DB_RE = re.compile(r"^auditra_b3_demo_[a-z0-9_]+_test$")
API_PORT = 8200
WEB_PORT = 3200
API_URL = f"http://127.0.0.1:{API_PORT}"
WEB_URL = f"http://127.0.0.1:{WEB_PORT}"


def generate_owned_demo_db_name() -> str:
    """Return a unique safe disposable database name ending in `_test`."""
    ts = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    return f"auditra_b3_demo_{ts}_{uuid4().hex[:6]}_test"


def resolve_demo_db_url(db_name: str, *, base_url_override: str | None = None) -> str:
    """Validate safe DB name + loopback host and render database URL."""
    if not _SAFE_DB_RE.match(db_name):
        raise ValueError(f"Unsafe demo database name: {db_name!r}")
    raw_base = base_url_override or get_settings().database_url
    base = make_url(raw_base)
    host = (base.host or "").lower()
    if host not in {"localhost", "127.0.0.1", "::1"}:
        raise RuntimeError(f"Refusing non-local PostgreSQL host: {host!r}")
    return base.set(database=db_name).render_as_string(hide_password=False)


def create_owned_demo_db(db_url: str, db_name: str) -> bool:
    """Create a brand-new database strictly if it does not already exist; refuse collisions."""
    if not _SAFE_DB_RE.match(db_name):
        raise ValueError(f"Unsafe demo database name: {db_name!r}")
    parsed = make_url(db_url)
    if parsed.database != db_name:
        raise RuntimeError("Database URL name mismatch.")
    host = (parsed.host or "").lower()
    if host not in {"localhost", "127.0.0.1", "::1"}:
        raise RuntimeError(f"Refusing non-local PostgreSQL host: {host!r}")

    admin_url = parsed.set(database="postgres").render_as_string(hide_password=False)
    eng = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        with eng.connect() as conn:
            exists = conn.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :db"),
                {"db": db_name},
            ).scalar_one_or_none()
            if exists is not None:
                raise RuntimeError(
                    f"Refusing to overwrite pre-existing database {db_name!r}."
                )
            conn.execute(text(f'CREATE DATABASE "{db_name}"'))
            return True
    finally:
        eng.dispose()


def drop_owned_demo_db(db_url: str, db_name: str, *, created_by_this_run: bool) -> None:
    """Drop ONLY a database demonstrably created by this run."""
    if not created_by_this_run:
        return
    if not _SAFE_DB_RE.match(db_name):
        raise ValueError(f"Refusing to drop unsafe database name: {db_name!r}")
    parsed = make_url(db_url)
    if parsed.database != db_name:
        raise RuntimeError("Database URL name mismatch during cleanup.")
    host = (parsed.host or "").lower()
    if host not in {"localhost", "127.0.0.1", "::1"}:
        raise RuntimeError(f"Refusing non-local cleanup host: {host!r}")

    admin_url = parsed.set(database="postgres").render_as_string(hide_password=False)
    eng = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        with eng.connect() as conn:
            conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = :db AND pid <> pg_backend_pid()"
                ),
                {"db": db_name},
            )
            conn.execute(text(f'DROP DATABASE IF EXISTS "{db_name}"'))
    finally:
        eng.dispose()


def _make_img(fmt: str, size=(96, 72), color=(30, 110, 200)) -> bytes:
    buf = BytesIO()
    Image.new("RGB", size, color).save(buf, format=fmt)
    return buf.getvalue()


def _wait_http(url: str, timeout_s: float = 45.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            with urlopen(url, timeout=3) as resp:
                if resp.status == 200:
                    return
        except Exception:
            time.sleep(0.5)
    raise RuntimeError(f"Timed out waiting for {url}")


def _seed_demo_data(db_url: str, storage_dir: Path, assets_dir: Path) -> dict[str, str]:
    os.environ["AUDITRA_DATABASE_URL"] = db_url
    get_settings.cache_clear()
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    command.upgrade(cfg, "head")

    settings = Settings(environment="test", database_url=db_url, evidence_storage_dir=storage_dir)
    eng = build_engine(settings)
    storage = LocalEvidenceStorage(storage_dir)

    admin_email = "admin.live@demo.auditra.local"
    admin_pw = "LiveAdmin!2026"
    auditor_email = "auditor.live@demo.auditra.local"
    auditor_pw = "LiveAuditor!2026"
    dealer_email = "dealer.live@demo.auditra.local"
    dealer_pw = "LiveDealer!2026"

    xlsx_path = assets_dir / "synthetic_54q_checklist.xlsx"
    xlsx_path.write_bytes(build_synthetic_54_question_xlsx_bytes())
    jpg_bytes = _make_img("JPEG", (96, 72), (35, 130, 210))
    png_bytes = _make_img("PNG", (96, 72), (40, 160, 95))
    jpg_path = assets_dir / "sample_proof.jpg"
    png_path = assets_dir / "sample_ref.png"
    jpg_path.write_bytes(jpg_bytes)
    png_path.write_bytes(png_bytes)

    # Distinct synthetic photos (25 images with unique colors/pixels) for multi-batch 54-Q capture tests.
    batch_imgs_dir = assets_dir / "batch_photos"
    batch_imgs_dir.mkdir(parents=True, exist_ok=True)
    batch_photo_paths: list[str] = []
    for idx in range(25):
        r = (idx * 29 + 30) % 240
        g = (idx * 53 + 60) % 240
        b = (idx * 71 + 90) % 240
        p = batch_imgs_dir / f"view_{idx + 1:02d}.jpg"
        p.write_bytes(_make_img("JPEG", (120, 90), (r, g, b)))
        batch_photo_paths.append(str(p))

    exact_10 = assets_dir / "exact_10mib.jpg"
    over_10 = assets_dir / "over_10mib.jpg"
    exact_pad = max(0, 10_485_760 - len(jpg_bytes))
    exact_10.write_bytes(jpg_bytes + b"\x00" * exact_pad)
    over_10.write_bytes(jpg_bytes + b"\x00" * (exact_pad + 1))

    now = datetime.now(timezone.utc)
    try:
        sf = build_session_factory(eng)
        with session_scope(sf) as s:
            s.add(Company(company_id="comp_demo", name="Voltra Demo Motors"))
            s.flush()
            s.add_all([
                Account(user_id="usr_adm_live", email=admin_email, full_name="Demo Admin", role="ADMIN", status="active", company_id="comp_demo", password_hash=hash_password(admin_pw)),
                Account(user_id="usr_aud_live", email=auditor_email, full_name="Demo Auditor", role="AUDITOR", status="active", company_id="comp_demo", password_hash=hash_password(auditor_pw)),
                Account(user_id="usr_dlr_live", email=dealer_email, full_name="Demo Dealer A", role="DEALER", status="active", company_id="comp_demo", password_hash=hash_password(dealer_pw)),
                Account(user_id="usr_dlr_b", email="dealerb.live@demo.auditra.local", full_name="Demo Dealer B", role="DEALER", status="active", company_id="comp_demo", password_hash=hash_password(dealer_pw)),
                Account(user_id="usr_dlr_c", email="dealerc.live@demo.auditra.local", full_name="Demo Dealer C", role="DEALER", status="active", company_id="comp_demo", password_hash=hash_password(dealer_pw)),
            ])
            s.flush()
            s.add_all([
                Outlet(outlet_id="out_live_a", company_id="comp_demo", code="VLT-A", name="Voltra Pune Alpha", city="Pune", region="West", status="active", assigned_dealer_user_id="usr_dlr_live"),
                Outlet(outlet_id="out_live_b", company_id="comp_demo", code="VLT-B", name="Voltra Mumbai Beta", city="Mumbai", region="West", status="active", assigned_dealer_user_id="usr_dlr_b"),
                Outlet(outlet_id="out_live_c", company_id="comp_demo", code="VLT-C", name="Voltra Nashik Gamma", city="Nashik", region="West", status="active", assigned_dealer_user_id="usr_dlr_c"),
            ])
            s.flush()
            s.add(Checklist(checklist_id="chk_6rule_live", version="1.0.0", title="6-Rule Weighted Demo", status="published", source_kind="manual", revision=2, published_at=now, created_by="usr_adm_live"))
            s.flush()
            weights = [
                ("r_w20_a", 20, "critical"),
                ("r_w20_b", 20, "major"),
                ("r_w15_a", 15, "major"),
                ("r_w15_b", 15, "minor"),
                ("r_w15_c", 15, "minor"),
                ("r_w15_d", 15, "minor"),
            ]
            for idx, (rid, w, sev) in enumerate(weights, start=1):
                s.add(ChecklistRule(checklist_id="chk_6rule_live", version="1.0.0", rule_id=rid, title=f"Rule {rid}", category="store_operations", criterion=f"Verify {rid}", required_view=f"Full view of {rid}", weight=w, severity=sev, answer_type_status="confirmed", display_order=idx))
            s.flush()

            # Pre-submitted 6-rule audit for Journey B (NOT pre-approved — auditor completes mandatory task_specs & approves through browser UI!).
            aid_a = "aud_live_6rule"
            s.add(Audit(audit_id=aid_a, company_id="comp_demo", outlet_id="out_live_a", checklist_id="chk_6rule_live", checklist_version="1.0.0", assigned_auditor_user_id="usr_aud_live", assigned_auditor_display_name="Demo Auditor", status="correction_open", lifecycle_version="v3", revision=8, due_at=now + timedelta(days=5), submitted_at=now - timedelta(hours=2), reviewed_at=now - timedelta(hours=1)))
            # Outlet B baseline 95.0 (must rank #1 above Outlet A even after A improves to 100.0)
            aid_b = "aud_live_outlet_b"
            s.add(Audit(audit_id=aid_b, company_id="comp_demo", outlet_id="out_live_b", checklist_id="chk_6rule_live", checklist_version="1.0.0", assigned_auditor_user_id="usr_aud_live", assigned_auditor_display_name="Demo Auditor", status="correction_open", lifecycle_version="v3", revision=8, due_at=now + timedelta(days=5), submitted_at=now - timedelta(hours=2), reviewed_at=now - timedelta(hours=1)))
            # Fresh overdue audit for worker overdue notification sweep verification
            aid_overdue = "aud_live_overdue"
            s.add(Audit(audit_id=aid_overdue, company_id="comp_demo", outlet_id="out_live_c", checklist_id="chk_6rule_live", checklist_version="1.0.0", assigned_auditor_user_id="usr_aud_live", assigned_auditor_display_name="Demo Auditor", status="assigned", lifecycle_version="v3", revision=1, due_at=now - timedelta(hours=2)))
            s.flush()

            for aid in (aid_a, aid_b, aid_overdue):
                for idx, (rid, w, sev) in enumerate(weights, start=1):
                    s.add(AuditRule(audit_id=aid, rule_id=rid, checklist_id="chk_6rule_live", checklist_version="1.0.0", title_snapshot=f"Rule {rid}", category_snapshot="store_operations", criterion_snapshot=f"Verify {rid}", required_view_snapshot=f"Full view of {rid}", weight_snapshot=w, severity_snapshot=sev, display_order_snapshot=idx))
            s.flush()

            orig_bytes = _make_img("JPEG", (96, 72), (180, 50, 50))
            s.add(PrivacyConsent(consent_id="cns_live_a", audit_id=aid_a, company_id="comp_demo", granted_by="usr_dlr_live", external_processing_consented=True, retention_policy_acknowledged=True))
            s.flush()
            for idx, rid in enumerate(("r_w20_a", "r_w15_a"), start=1):
                key = f"ev_orig_live_{idx}.jpg"
                storage.put_bytes(key, orig_bytes, content_type="image/jpeg")
                ev = Evidence(evidence_id=f"ev_orig_live_{idx}", audit_id=aid_a, rule_id=rid, uploaded_by="usr_dlr_live", upload_sequence=1, storage_key=key, media_type="image/jpeg", byte_size=len(orig_bytes), sha256_hex=hashlib.sha256(orig_bytes).hexdigest(), evidence_purpose="submission")
                s.add(ev)
                s.flush()
                ar = s.get(AuditRule, (aid_a, rid))
                assert ar is not None
                ar.latest_evidence_id = ev.evidence_id
                ar.last_upload_sequence = 1
                process_evidence_privacy_derivation(
                    s,
                    evidence=ev,
                    raw_bytes=orig_bytes,
                    storage=storage,
                    explicit_clearance=True,
                    cleared_by_user_id="usr_aud_live",
                    reviewer_role="AUDITOR",
                    clearance_decision="clear_no_mask",
                    clearance_note="Synthetic non-sensitive test fixture.",
                )

            s.add(AuditBaseline(baseline_id="bsl_live_a", audit_id=aid_a, company_id="comp_demo", outlet_id="out_live_a", approved_by="usr_aud_live", approved_at=now - timedelta(hours=1), audit_revision=8, total_scorable_weight_t=100, passed_weight_p=65, failed_weight_f=35, exempt_weight=0, coverage_numerator=10000, original_score_num=6500, original_score_den=100, original_score_display="65.0", original_grade="Needs improvement", unresolved_critical_count=1))
            s.add(AuditBaseline(baseline_id="bsl_live_b", audit_id=aid_b, company_id="comp_demo", outlet_id="out_live_b", approved_by="usr_aud_live", approved_at=now - timedelta(hours=1), audit_revision=8, total_scorable_weight_t=100, passed_weight_p=95, failed_weight_f=5, exempt_weight=0, coverage_numerator=10000, original_score_num=9500, original_score_den=100, original_score_display="95.0", original_grade="Excellent", unresolved_critical_count=0))
            s.flush()

            for rid, w, sev in weights:
                out_a = "fail" if rid in {"r_w20_a", "r_w15_a"} else "pass"
                s.add(AuditBaselineItem(item_id=f"bli_a_{rid}", baseline_id="bsl_live_a", audit_id=aid_a, rule_id=rid, weight_snapshot=w, severity_snapshot=sev, final_outcome=out_a))
                s.add(AuditBaselineItem(item_id=f"bli_b_{rid}", baseline_id="bsl_live_b", audit_id=aid_b, rule_id=rid, weight_snapshot=w, severity_snapshot=sev, final_outcome="pass"))
            s.flush()

            s.add_all([
                CorrectiveTask(task_id="tsk_live_w20", audit_id=aid_a, baseline_id="bsl_live_a", company_id="comp_demo", outlet_id="out_live_a", rule_id="r_w20_a", owner_user_id="usr_dlr_live", issued_by="usr_aud_live", revision=1, status="open", weight_snapshot=20, severity="critical", instruction="Replace primary fascia signage with illuminated compliant panel.", proof_requirement="Wide daylight exterior view.", due_at=now + timedelta(days=5), verified_credit_granted=False),
                CorrectiveTask(task_id="tsk_live_w15", audit_id=aid_a, baseline_id="bsl_live_a", company_id="comp_demo", outlet_id="out_live_a", rule_id="r_w15_a", owner_user_id="usr_dlr_live", issued_by="usr_aud_live", revision=1, status="open", weight_snapshot=15, severity="major", instruction="Reprint and mount readable specification labels.", proof_requirement="Close-up glare-free photo.", due_at=now + timedelta(days=5), verified_credit_granted=False),
            ])
    finally:
        eng.dispose()

    return {
        "backend_url": API_URL,
        "base_url": WEB_URL,
        "db_name": make_url(db_url).database or "",
        "xlsx_54q_path": str(xlsx_path),
        "admin_email": admin_email,
        "admin_password": admin_pw,
        "auditor_email": auditor_email,
        "auditor_password": auditor_pw,
        "dealer_email": dealer_email,
        "dealer_password": dealer_pw,
        "audit_6rule_id": "aud_live_6rule",
        "audit_overdue_id": "aud_live_overdue",
        "outlet_a_id": "out_live_a",
        "outlet_b_id": "out_live_b",
        "outlet_c_id": "out_live_c",
        "sample_jpeg_path": str(jpg_path),
        "sample_png_path": str(png_path),
        "exact_10mib_path": str(exact_10),
        "over_10mib_path": str(over_10),
        "batch_photos_dir": str(batch_imgs_dir),
    }


def main() -> int:
    db_name = generate_owned_demo_db_name()
    db_url = resolve_demo_db_url(db_name)
    tmp_root = Path(tempfile.mkdtemp(prefix="auditra_live_b3_"))
    storage_dir = tmp_root / "storage"
    assets_dir = tmp_root / "assets"
    storage_dir.mkdir(parents=True)
    assets_dir.mkdir(parents=True)
    state_file = tmp_root / "live_state.json"

    created_db = False
    api_proc: subprocess.Popen[str] | None = None
    web_proc: subprocess.Popen[str] | None = None
    api_log = None
    web_log = None
    try:
        print(f"[live-b3] Allocating unique owned disposable database: {db_name}")
        print(f"[live-b3] Storage dir: {storage_dir} | Provider mode: OFFLINE (GEMINI_API_KEY unset)")
        created_db = create_owned_demo_db(db_url, db_name)
        state = _seed_demo_data(db_url, storage_dir, assets_dir)
        state_file.write_text(json.dumps(state), encoding="utf-8")

        api_env = {
            **os.environ,
            "AUDITRA_ENVIRONMENT": "development",
            "AUDITRA_DATABASE_URL": db_url,
            "AUDITRA_TEST_DATABASE_URL": db_url,
            "AUDITRA_EVIDENCE_STORAGE_DIR": str(storage_dir),
            "AUDITRA_STORAGE_BACKEND": "local",
            "AUDITRA_GEMINI_API_KEY": "",
            "AUDITRA_ANALYSIS_AUTO_DISPATCH": "false",
            "AUDITRA_ALLOW_DEV_HEADER_AUTH": "false",
            "AUDITRA_COOKIE_SECURE": "false",
            "AUDITRA_TRUSTED_ORIGINS": f'["{WEB_URL}","http://localhost:{WEB_PORT}"]',
            "AUDITRA_CORS_ORIGINS": f'["{WEB_URL}","http://localhost:{WEB_PORT}"]',
        }
        api_log = open(tmp_root / "api.log", "w", encoding="utf-8")
        api_proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "auditra.main:app", "--host", "127.0.0.1", "--port", str(API_PORT)],
            cwd=str(BACKEND_DIR),
            env=api_env,
            stdout=api_log,
            stderr=subprocess.STDOUT,
            text=True,
        )
        _wait_http(f"{API_URL}/health/ready")
        print("[live-b3] FastAPI ready on", API_URL)

        # Drain standalone worker once (includes overdue sweep for aud_live_overdue)
        worker_pre = subprocess.run(
            [sys.executable, "-m", "auditra.worker", "--once"],
            cwd=str(BACKEND_DIR),
            env=api_env,
            check=False,
        )

        web_env = {
            **os.environ,
            "BACKEND_API_BASE_URL": API_URL,
            "PORT": str(WEB_PORT),
            "PW_LIVE_BASE_URL": WEB_URL,
            "PW_LIVE_BACKEND_URL": API_URL,
            "AUDITRA_LIVE_STATE_FILE": str(state_file),
        }
        web_log = open(tmp_root / "web.log", "w", encoding="utf-8")
        web_proc = subprocess.Popen(
            ["node", "node_modules/next/dist/bin/next", "start", "-H", "127.0.0.1", "-p", str(WEB_PORT)],
            cwd=str(WEB_DIR),
            env=web_env,
            stdout=web_log,
            stderr=subprocess.STDOUT,
            text=True,
        )
        _wait_http(f"{WEB_URL}/login")
        print("[live-b3] Next.js ready on", WEB_URL)

        pw_run = subprocess.run(
            ["npm.cmd", "run", "test:e2e:live"],
            cwd=str(WEB_DIR),
            env=web_env,
            check=False,
        )

        worker_post = subprocess.run(
            [sys.executable, "-m", "auditra.worker", "--once"],
            cwd=str(BACKEND_DIR),
            env=api_env,
            check=False,
        )
        print(
            f"[live-b3] worker_pre_exit={worker_pre.returncode} "
            f"playwright_exit={pw_run.returncode} worker_post_exit={worker_post.returncode}"
        )
        if pw_run.returncode != 0:
            print("=== API LOG TAIL ===")
            print((tmp_root / "api.log").read_text(encoding="utf-8")[-2000:])
            print("=== WEB LOG TAIL ===")
            print((tmp_root / "web.log").read_text(encoding="utf-8")[-2000:])
        return 0 if (pw_run.returncode == 0 and worker_pre.returncode == 0 and worker_post.returncode == 0) else 1
    finally:
        for proc in (web_proc, api_proc):
            if proc is not None and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
        for fh in (web_log, api_log):
            if fh is not None:
                fh.close()
        try:
            drop_owned_demo_db(db_url, db_name, created_by_this_run=created_db)
        except Exception as exc:
            print(f"[live-b3] Warning dropping owned temp DB {db_name}: {exc}")
        shutil.rmtree(tmp_root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
