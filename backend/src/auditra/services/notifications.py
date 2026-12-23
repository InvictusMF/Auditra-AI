"""Durable prioritized notifications service aligned with Notification ORM table."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from fastapi import status
from sqlalchemy import case, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from auditra.api.errors import ApiError
from auditra.models import Notification

_EVENT_PRIORITY_MAP: dict[str, tuple[int, str]] = {
    "alert": (0, "critical"),
    "task_overdue": (0, "critical"),
    "repeat_failure_alert": (0, "critical"),
    "submission_ready_for_review": (1, "high"),
    "baseline_approved": (1, "high"),
    "proof_submitted": (1, "high"),
    "proof_rejected": (1, "high"),
    "proof_accepted": (2, "normal"),
    "info": (3, "low"),
}


def priority_for_event(event_type: str) -> str:
    return _EVENT_PRIORITY_MAP.get(event_type, (2, "normal"))[1]


def emit_notification(
    session: Session,
    *,
    recipient_user_id: str,
    company_id: str,
    audit_id: str | None = None,
    task_id: str | None = None,
    event_type: str,
    priority: str | None = None,
    title: str,
    body: str,
    dedupe_key: str,
    deep_link: str | None = None,
    created_at: datetime | None = None,
) -> Notification | None:
    """Persist a deduplicated durable notification (`ON CONFLICT DO NOTHING` on `(recipient_user_id, dedupe_key)`)."""
    del priority
    ts = created_at or datetime.now(timezone.utc)
    resolved_link = deep_link or (
        f"/tasks/{task_id}" if task_id else (f"/audits/{audit_id}" if audit_id else "/notifications")
    )
    stmt = (
        pg_insert(Notification)
        .values(
            notification_id=f"ntf_{uuid4().hex[:16]}",
            recipient_user_id=recipient_user_id,
            company_id=company_id,
            audit_id=audit_id,
            task_id=task_id,
            event_type=event_type,
            dedupe_key=dedupe_key,
            title=title[:255],
            message=body,
            deep_link=resolved_link[:255],
            created_at=ts,
        )
        .on_conflict_do_nothing(index_elements=["recipient_user_id", "dedupe_key"])
        .returning(Notification.notification_id)
    )
    inserted_id = session.execute(stmt).scalar_one_or_none()
    if inserted_id is None:
        return None
    return session.get(Notification, inserted_id)


def list_user_notifications(
    session: Session,
    *,
    user_id: str,
    company_id: str | None = None,
    unread_only: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[Notification], int, int]:
    """Return `(items, total_matching, unread_count)` ordered unread-first, then event priority, then newest."""
    priority_rank = case(
        (Notification.event_type.in_(("alert", "task_overdue", "repeat_failure_alert")), 0),
        (Notification.event_type.in_(("submission_ready_for_review", "baseline_approved", "proof_submitted", "proof_rejected")), 1),
        (Notification.event_type == "info", 3),
        else_=2,
    )
    base_where = [Notification.recipient_user_id == user_id]
    if company_id:
        base_where.append(Notification.company_id == company_id)

    unread_count = (
        session.scalar(
            select(func.count())
            .select_from(Notification)
            .where(*base_where, Notification.read_at.is_(None))
        )
        or 0
    )
    filters = list(base_where)
    if unread_only:
        filters.append(Notification.read_at.is_(None))
    total = session.scalar(select(func.count()).select_from(Notification).where(*filters)) or 0
    rows = (
        session.execute(
            select(Notification)
            .where(*filters)
            .order_by(
                case((Notification.read_at.is_(None), 0), else_=1),
                priority_rank.asc(),
                Notification.created_at.desc(),
                Notification.notification_id.desc(),
            )
            .limit(max(1, min(limit, 200)))
            .offset(max(0, offset))
        )
        .scalars()
        .all()
    )
    return list(rows), int(total), int(unread_count)


def mark_notification_read(
    session: Session,
    *,
    notification_id: str,
    user_id: str,
    company_id: str | None = None,
    now: datetime | None = None,
) -> Notification:
    """Mark one notification read, enforcing recipient ownership."""
    notif = session.execute(
        select(Notification).where(Notification.notification_id == notification_id)
    ).scalar_one_or_none()
    if notif is None or notif.recipient_user_id != user_id or (company_id and notif.company_id != company_id):
        raise ApiError(status.HTTP_404_NOT_FOUND, "NOT_FOUND", "Notification not found.")
    if notif.read_at is None:
        notif.read_at = now or datetime.now(timezone.utc)
        session.flush()
    return notif


def sweep_overdue_notifications(
    session: Session,
    *,
    now: datetime | None = None,
) -> int:
    """Idempotently emit deduplicated overdue alerts for active audits and corrective tasks.

    Returns the count of newly inserted notifications (0 on repeated/concurrent runs).
    """
    from auditra.models import Account, Audit, CorrectiveTask, Outlet

    ts = now or datetime.now(timezone.utc)
    inserted = 0

    admin_ids = list(
        session.execute(
            select(Account.user_id).where(Account.role == "ADMIN", Account.status == "active")
        )
        .scalars()
        .all()
    )

    # 1. Overdue active audits (assigned / in_progress / retake_requested)
    audits = (
        session.execute(
            select(Audit, Outlet)
            .join(Outlet, Outlet.outlet_id == Audit.outlet_id)
            .where(Audit.status.in_(("assigned", "in_progress", "retake_requested")))
        )
        .all()
    )
    for audit, outlet in audits:
        eff_due = audit.active_retake_due_at or audit.due_at
        due_utc = eff_due.replace(tzinfo=timezone.utc) if eff_due.tzinfo is None else eff_due.astimezone(timezone.utc)
        if ts <= due_utc:
            continue
        due_tag = due_utc.strftime("%Y%m%dT%H%MZ")
        recipients = set(admin_ids)
        if outlet.assigned_dealer_user_id:
            recipients.add(outlet.assigned_dealer_user_id)
        if audit.status == "retake_requested":
            recipients.add(audit.assigned_auditor_user_id)
        for uid in sorted(recipients):
            res = emit_notification(
                session,
                recipient_user_id=uid,
                company_id=audit.company_id,
                audit_id=audit.audit_id,
                event_type="task_overdue",
                priority="critical",
                title=f"Overdue Audit: {outlet.code}",
                body=f"Audit {audit.audit_id} ({audit.status}) passed its deadline.",
                dedupe_key=f"overdue:audit:{audit.audit_id}:{due_tag}",
                deep_link=f"/audits/{audit.audit_id}",
                created_at=ts,
            )
            if res is not None:
                inserted += 1

    # 2. Overdue unresolved corrective tasks
    tasks = (
        session.execute(
            select(CorrectiveTask, Audit)
            .join(Audit, Audit.audit_id == CorrectiveTask.audit_id)
            .where(CorrectiveTask.status != "resolved")
        )
        .all()
    )
    for task, audit in tasks:
        due_utc = task.due_at.replace(tzinfo=timezone.utc) if task.due_at.tzinfo is None else task.due_at.astimezone(timezone.utc)
        if ts <= due_utc:
            continue
        due_tag = due_utc.strftime("%Y%m%dT%H%MZ")
        recipients = {task.owner_user_id, audit.assigned_auditor_user_id, *admin_ids}
        for uid in sorted(recipients):
            res = emit_notification(
                session,
                recipient_user_id=uid,
                company_id=task.company_id,
                audit_id=task.audit_id,
                task_id=task.task_id,
                event_type="task_overdue",
                priority="critical",
                title=f"Overdue Corrective Task: {task.rule_id}",
                body=f"Task {task.task_id} ({task.status}) passed its deadline.",
                dedupe_key=f"overdue:task:{task.task_id}:{due_tag}",
                deep_link=f"/tasks/{task.task_id}",
                created_at=ts,
            )
            if res is not None:
                inserted += 1

    session.flush()
    return inserted
