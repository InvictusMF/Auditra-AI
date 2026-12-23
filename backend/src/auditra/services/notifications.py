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
