import type { AccountRole, AuditSummaryDto } from "./contracts-b2";
import type { CorrectiveTaskDto, NotificationDto } from "./contracts-b3";

const SEVERITY_RANK: Record<string, number> = {
  critical: 0,
  major: 1,
  minor: 2,
};

const TASK_STATUS_RANK: Record<string, number> = {
  awaiting_verification: 0,
  open: 1,
  in_progress: 2,
  resolved: 3,
};

const AUDIT_PRIORITY_STATUS_RANK: Record<string, number> = {
  submitted: 0,
  resubmitted: 0,
  in_review: 1,
  correction_open: 2,
  retake_requested: 3,
  in_progress: 4,
  assigned: 5,
  closed: 6,
  review_completed: 6,
  superseded: 7,
};

/**
 * Deterministic Batch 3 queue ordering:
 * overdue first -> active review status -> earliest due -> stable audit_id.
 */
export function sortAuditorQueue(audits: readonly AuditSummaryDto[]): AuditSummaryDto[] {
  return [...audits].sort((a, b) => {
    const overdueDiff = Number(b.is_overdue) - Number(a.is_overdue);
    if (overdueDiff !== 0) {
      return overdueDiff;
    }
    const statusDiff =
      (AUDIT_PRIORITY_STATUS_RANK[a.status] ?? 9) -
      (AUDIT_PRIORITY_STATUS_RANK[b.status] ?? 9);
    if (statusDiff !== 0) {
      return statusDiff;
    }
    const dueA = Date.parse(a.active_retake_due_at ?? a.due_at);
    const dueB = Date.parse(b.active_retake_due_at ?? b.due_at);
    if (Number.isFinite(dueA) && Number.isFinite(dueB) && dueA !== dueB) {
      return dueA - dueB;
    }
    return a.audit_id.localeCompare(b.audit_id);
  });
}

/**
 * Deterministic corrective task ordering:
 * open/pending before resolved -> severity -> overdue -> earliest due -> stable task_id.
 */
export function sortCorrectiveTasks(
  tasks: readonly CorrectiveTaskDto[],
  nowMs: number = Date.now(),
): CorrectiveTaskDto[] {
  return [...tasks].sort((a, b) => {
    const aResolved = a.status === "resolved" ? 1 : 0;
    const bResolved = b.status === "resolved" ? 1 : 0;
    if (aResolved !== bResolved) {
      return aResolved - bResolved;
    }
    const sevDiff =
      (SEVERITY_RANK[a.severity] ?? 3) - (SEVERITY_RANK[b.severity] ?? 3);
    if (sevDiff !== 0) {
      return sevDiff;
    }
    const aDue = Date.parse(a.due_at);
    const bDue = Date.parse(b.due_at);
    const aOver = a.status !== "resolved" && Number.isFinite(aDue) && aDue < nowMs;
    const bOver = b.status !== "resolved" && Number.isFinite(bDue) && bDue < nowMs;
    if (aOver !== bOver) {
      return Number(bOver) - Number(aOver);
    }
    const stDiff =
      (TASK_STATUS_RANK[a.status] ?? 4) - (TASK_STATUS_RANK[b.status] ?? 4);
    if (stDiff !== 0) {
      return stDiff;
    }
    if (Number.isFinite(aDue) && Number.isFinite(bDue) && aDue !== bDue) {
      return aDue - bDue;
    }
    return a.task_id.localeCompare(b.task_id);
  });
}

export function isTaskOverdue(
  task: Pick<CorrectiveTaskDto, "status" | "due_at">,
  nowMs: number = Date.now(),
): boolean {
  if (task.status === "resolved") {
    return false;
  }
  const dueMs = Date.parse(task.due_at);
  return Number.isFinite(dueMs) && dueMs < nowMs;
}

/**
 * Resolve backend notification deep links safely to role-appropriate app routes.
 * Rejects absolute URLs, protocol-relative URLs, traversal, and foreign prefixes.
 */
export function resolveNotificationHref(
  notification: Pick<NotificationDto, "deep_link" | "audit_id" | "task_id">,
  role: AccountRole,
): string | null {
  if (notification.task_id) {
    return `/tasks/${encodeURIComponent(notification.task_id)}`;
  }
  if (notification.audit_id) {
    const id = encodeURIComponent(notification.audit_id);
    if (role === "ADMIN") {
      return `/admin/audits/${id}`;
    }
    if (role === "AUDITOR") {
      return `/auditor/audits/${id}`;
    }
    return `/dealer/audits/${id}`;
  }
  const raw = notification.deep_link?.trim() ?? "";
  if (
    !raw.startsWith("/") ||
    raw.startsWith("//") ||
    raw.includes("..") ||
    raw.includes("\\") ||
    raw.includes(":")
  ) {
    return null;
  }
  const taskMatch = /^\/tasks\/([A-Za-z0-9._-]+)$/.exec(raw);
  if (taskMatch) {
    return `/tasks/${encodeURIComponent(taskMatch[1])}`;
  }
  const auditMatch = /^\/audits\/([A-Za-z0-9._-]+)$/.exec(raw);
  if (auditMatch) {
    const id = encodeURIComponent(auditMatch[1]);
    return role === "ADMIN"
      ? `/admin/audits/${id}`
      : role === "AUDITOR"
        ? `/auditor/audits/${id}`
        : `/dealer/audits/${id}`;
  }
  if (
    raw === "/notifications" ||
    raw === "/tasks" ||
    raw === "/analytics" ||
    raw === "/reports"
  ) {
    return raw;
  }
  return null;
}

export async function sha256HexFromBlob(blob: Blob): Promise<string> {
  const buf = await blob.arrayBuffer();
  const digest = await crypto.subtle.digest("SHA-256", buf);
  return Array.from(new Uint8Array(digest))
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
}

export function isValidIstDateString(value: string): boolean {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) {
    return false;
  }
  const [y, m, d] = value.split("-").map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d));
  return (
    dt.getUTCFullYear() === y &&
    dt.getUTCMonth() === m - 1 &&
    dt.getUTCDate() === d
  );
}

export function todayIstDateString(nowMs: number = Date.now()): string {
  const istOffsetMs = (5 * 60 + 30) * 60 * 1000;
  const shifted = new Date(nowMs + istOffsetMs);
  const y = shifted.getUTCFullYear();
  const m = String(shifted.getUTCMonth() + 1).padStart(2, "0");
  const d = String(shifted.getUTCDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

export function getPrivacyDispositionLabel(disposition: string | null): string {
  switch (disposition) {
    case "cleared":
      return "Privacy cleared (EXIF stripped)";
    case "blocked_consent_absent":
      return "Blocked — external processing consent not granted";
    case "blocked_consent_withdrawn":
      return "Blocked — external processing consent withdrawn";
    case "blocked_uncertain_masking":
      return "Blocked — masking uncertain (manual review)";
    case "blocked_insufficient_clearance":
      return "Blocked — insufficient privacy clearance";
    default:
      return disposition ? disposition.replace(/_/g, " ") : "Not evaluated";
  }
}

export function isJobRetryEligible(job: {
  status: string;
  verification_mode?: string | null;
  privacy_disposition?: string | null;
}): boolean {
  if (job.verification_mode === "manual_only") {
    return false;
  }
  if (
    job.privacy_disposition &&
    job.privacy_disposition !== "cleared"
  ) {
    return false;
  }
  return job.status === "failed" || job.status === "provider_unavailable";
}
