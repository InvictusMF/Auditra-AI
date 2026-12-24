"""Analytics SQL aggregation engine (`Asia/Kolkata` IST windows, competition ties, version compatibility)."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from fractions import Fraction
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import status
from sqlalchemy import select
from sqlalchemy.orm import Session

from auditra.api.errors import ApiError
from auditra.models import Audit, AuditBaseline, AuditBaselineItem, CorrectiveTask, Outlet
from auditra.services.scoring import format_fraction_pct_round_half_up

IST_TZ = ZoneInfo("Asia/Kolkata")


def ist_date_range_to_utc_half_open(
    start_date: date | None,
    end_date: date | None,
) -> tuple[datetime | None, datetime | None]:
    """Convert inclusive IST YYYY-MM-DD bounds to half-open `[start_utc, end_plus_1d_utc)` boundaries."""
    start_utc = (
        datetime.combine(start_date, time.min, tzinfo=IST_TZ).astimezone(timezone.utc)
        if start_date is not None
        else None
    )
    end_utc = (
        datetime.combine(end_date + timedelta(days=1), time.min, tzinfo=IST_TZ).astimezone(timezone.utc)
        if end_date is not None
        else None
    )
    return start_utc, end_utc


def _load_scoped_baselines(
    session: Session,
    *,
    company_id: str,
    checklist_id: str | None = None,
    checklist_version: str | None = None,
    region: str | None = None,
    outlet_id: str | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    require_compatible_version: bool = False,
) -> list[tuple[AuditBaseline, Audit, Outlet]]:
    start_utc, end_utc = ist_date_range_to_utc_half_open(start_date, end_date)
    stmt = (
        select(AuditBaseline, Audit, Outlet)
        .join(Audit, Audit.audit_id == AuditBaseline.audit_id)
        .join(Outlet, Outlet.outlet_id == Audit.outlet_id)
        .where(AuditBaseline.company_id == company_id, Audit.status != "superseded")
    )
    if checklist_id:
        stmt = stmt.where(Audit.checklist_id == checklist_id)
    if checklist_version:
        stmt = stmt.where(Audit.checklist_version == checklist_version)
    if region:
        stmt = stmt.where(Outlet.region == region)
    if outlet_id:
        stmt = stmt.where(Audit.outlet_id == outlet_id)
    if start_utc is not None:
        stmt = stmt.where(AuditBaseline.approved_at >= start_utc)
    if end_utc is not None:
        stmt = stmt.where(AuditBaseline.approved_at < end_utc)

    rows = list(session.execute(stmt.order_by(AuditBaseline.approved_at.asc())).all())
    if require_compatible_version and len({(a.checklist_id, a.checklist_version) for _, a, _ in rows}) > 1:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "INCOMPATIBLE_CHECKLIST_VERSIONS",
            "Cross-version trend/ranking aggregation requires filtering to a single compatible checklist_id/version.",
        )
    return rows


def _baseline_current_score_frac(
    session: Session,
    baseline: AuditBaseline,
) -> tuple[Fraction, Fraction, int]:
    """Return `(original_pct_fraction, current_pct_fraction, verified_weight_v)`."""
    tasks = (
        session.execute(
            select(CorrectiveTask).where(CorrectiveTask.audit_id == baseline.audit_id)
        )
        .scalars()
        .all()
    )
    v = sum(t.weight_snapshot for t in tasks if t.verified_credit_granted)
    t = baseline.total_scorable_weight_t
    orig = Fraction(100 * baseline.passed_weight_p, t)
    curr = Fraction(100 * (baseline.passed_weight_p + v), t)
    return orig, curr, v


def analytics_overview(session: Session, **filters: Any) -> dict[str, Any]:
    rows = _load_scoped_baselines(session, **filters)
    company_id = filters["company_id"]

    if not rows:
        return {
            "scored_audits": 0,
            "average_original_score": None,
            "average_current_score": None,
            "open_tasks": 0,
            "resolved_tasks": 0,
            "overdue_tasks": 0,
        }

    orig_sum = Fraction(0, 1)
    curr_sum = Fraction(0, 1)
    audit_ids = [b.audit_id for b, _, _ in rows]
    for b, _, _ in rows:
        orig, curr, _ = _baseline_current_score_frac(session, b)
        orig_sum += orig
        curr_sum += curr

    tasks = (
        session.execute(
            select(CorrectiveTask).where(
                CorrectiveTask.company_id == company_id,
                CorrectiveTask.audit_id.in_(audit_ids),
            )
        )
        .scalars()
        .all()
    )
    now = datetime.now(timezone.utc)
    open_t = sum(1 for tk in tasks if tk.status != "resolved")
    resolved_t = sum(1 for tk in tasks if tk.status == "resolved")
    overdue_t = sum(
        1
        for tk in tasks
        if tk.status != "resolved"
        and (tk.due_at.replace(tzinfo=timezone.utc) if tk.due_at.tzinfo is None else tk.due_at) < now
    )

    return {
        "scored_audits": len(rows),
        "average_original_score": format_fraction_pct_round_half_up(orig_sum / len(rows)),
        "average_current_score": format_fraction_pct_round_half_up(curr_sum / len(rows)),
        "open_tasks": open_t,
        "resolved_tasks": resolved_t,
        "overdue_tasks": overdue_t,
    }


def analytics_categories(session: Session, **filters: Any) -> list[dict[str, Any]]:
    rows = _load_scoped_baselines(session, **filters)
    if not rows:
        return []
    baseline_ids = [b.baseline_id for b, _, _ in rows]
    items = (
        session.execute(
            select(AuditBaselineItem).where(AuditBaselineItem.baseline_id.in_(baseline_ids))
        )
        .scalars()
        .all()
    )
    stats: dict[str, dict[str, int]] = {}
    for it in items:
        bucket = stats.setdefault(it.severity_snapshot, {"pass": 0, "fail": 0, "not_applicable": 0, "repeat_fails": 0})
        bucket[it.final_outcome] = bucket.get(it.final_outcome, 0) + 1
        if it.is_repeat_failure:
            bucket["repeat_fails"] += 1
    out = []
    for key in sorted(stats):
        st = stats[key]
        denom = st["pass"] + st["fail"]
        pass_rate = format_fraction_pct_round_half_up(Fraction(100 * st["pass"], denom)) if denom > 0 else None
        out.append({"category": key, **st, "pass_rate_pct": pass_rate})
    return out


def analytics_trends(session: Session, **filters: Any) -> list[dict[str, Any]]:
    rows = _load_scoped_baselines(session, require_compatible_version=True, **filters)
    by_day: dict[str, list[tuple[Fraction, Fraction]]] = {}
    for b, _, _ in rows:
        dt_utc = b.approved_at.replace(tzinfo=timezone.utc) if b.approved_at.tzinfo is None else b.approved_at
        ist_day = dt_utc.astimezone(IST_TZ).date().isoformat()
        orig, curr, _ = _baseline_current_score_frac(session, b)
        by_day.setdefault(ist_day, []).append((orig, curr))

    out = []
    for day_str in sorted(by_day):
        vals = by_day[day_str]
        avg_o = sum((v[0] for v in vals), Fraction(0, 1)) / len(vals)
        avg_c = sum((v[1] for v in vals), Fraction(0, 1)) / len(vals)
        out.append(
            {
                "ist_date": day_str,
                "audit_count": len(vals),
                "average_original_score": format_fraction_pct_round_half_up(avg_o),
                "average_current_score": format_fraction_pct_round_half_up(avg_c),
            }
        )
    return out


def analytics_rankings(session: Session, **filters: Any) -> dict[str, Any]:
    """Rank outlets with exact competition ties (`1, 1, 3`) and regional mean comparison."""
    rows = _load_scoped_baselines(session, require_compatible_version=True, **filters)
    if not rows:
        return {"rankings": [], "regional_averages": {}}

    latest_by_outlet: dict[str, tuple[AuditBaseline, Audit, Outlet]] = {}
    for b, a, o in rows:
        latest_by_outlet[o.outlet_id] = (b, a, o)

    scored: list[tuple[Fraction, Fraction, str, AuditBaseline, Outlet]] = []
    region_orig_scores: dict[str, list[Fraction]] = {}
    region_curr_scores: dict[str, list[Fraction]] = {}
    for oid, (b, _a, o) in latest_by_outlet.items():
        orig, curr, _ = _baseline_current_score_frac(session, b)
        scored.append((orig, curr, o.code, b, o))
        reg = o.region or "Unassigned"
        region_orig_scores.setdefault(reg, []).append(orig)
        region_curr_scores.setdefault(reg, []).append(curr)

    # Sort descending by exact rational immutable ORIGINAL score, then ascending outlet code
    scored.sort(key=lambda item: (-item[0], item[2]))

    regional_avg_orig_map = {
        reg: format_fraction_pct_round_half_up(sum(vals, Fraction(0, 1)) / len(vals))
        for reg, vals in sorted(region_orig_scores.items())
    }
    regional_avg_curr_map = {
        reg: format_fraction_pct_round_half_up(sum(vals, Fraction(0, 1)) / len(vals))
        for reg, vals in sorted(region_curr_scores.items())
    }

    rankings: list[dict[str, Any]] = []
    prev_score: Fraction | None = None
    current_rank = 0
    for idx, (orig, curr, code, b, o) in enumerate(scored, start=1):
        if prev_score is None or orig != prev_score:
            current_rank = idx
            prev_score = orig
        reg = o.region or "Unassigned"
        approved_utc = b.approved_at.replace(tzinfo=timezone.utc) if b.approved_at.tzinfo is None else b.approved_at
        rankings.append(
            {
                "rank": current_rank,
                "outlet_id": o.outlet_id,
                "outlet_code": code,
                "outlet_name": o.name,
                "region": o.region,
                "audit_id": b.audit_id,
                "approved_at": approved_utc.isoformat().replace("+00:00", "Z"),
                "original_score": b.original_score_display,
                "current_score": format_fraction_pct_round_half_up(curr),
                "regional_average_original_score": regional_avg_orig_map.get(reg),
                "regional_average_current_score": regional_avg_curr_map.get(reg),
                "ranking_basis": "original_score",
            }
        )
    return {
        "rankings": rankings,
        "regional_averages": regional_avg_orig_map,
        "regional_averages_current": regional_avg_curr_map,
    }


def analytics_corrective_actions(session: Session, *, company_id: str, outlet_id: str | None = None) -> dict[str, Any]:
    stmt = select(CorrectiveTask).where(CorrectiveTask.company_id == company_id)
    if outlet_id:
        stmt = stmt.where(CorrectiveTask.outlet_id == outlet_id)
    tasks = list(session.execute(stmt).scalars().all())
    by_status = {"open": 0, "in_progress": 0, "awaiting_verification": 0, "resolved": 0}
    for tk in tasks:
        by_status[tk.status] = by_status.get(tk.status, 0) + 1
    total = len(tasks)
    closure_pct = format_fraction_pct_round_half_up(Fraction(100 * by_status["resolved"], total)) if total > 0 else None
    return {"total_tasks": total, "by_status": by_status, "closure_rate_pct": closure_pct}


def analytics_drilldown(session: Session, **filters: Any) -> list[dict[str, Any]]:
    rows = _load_scoped_baselines(session, **filters)
    out = []
    for b, a, o in rows:
        _orig, curr, v = _baseline_current_score_frac(session, b)
        out.append(
            {
                "audit_id": a.audit_id,
                "outlet_id": o.outlet_id,
                "outlet_code": o.code,
                "checklist_id": a.checklist_id,
                "checklist_version": a.checklist_version,
                "approved_at": b.approved_at.isoformat(),
                "original_score": b.original_score_display,
                "current_score": format_fraction_pct_round_half_up(curr),
                "verified_weight_v": v,
                "audit_status": a.status,
            }
        )
    return out
