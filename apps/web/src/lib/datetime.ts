import type { AuditStatus } from "./contracts-b2";

export const IST_TIMEZONE = "Asia/Kolkata" as const;
export const IST_LABEL = "IST (Asia/Kolkata)" as const;
const IST_OFFSET_MS = (5 * 60 + 30) * 60 * 1000;

const ACTIVE_DEADLINE_STATUSES = new Set<string>([
  "assigned",
  "in_progress",
  "retake_requested",
]);

const istDateTimeFormatter = new Intl.DateTimeFormat("en-IN", {
  timeZone: IST_TIMEZONE,
  day: "2-digit",
  month: "short",
  year: "numeric",
  hour: "2-digit",
  minute: "2-digit",
  hour12: true,
});

const istDateFormatter = new Intl.DateTimeFormat("en-IN", {
  timeZone: IST_TIMEZONE,
  day: "2-digit",
  month: "short",
  year: "numeric",
});

function pad2(n: number): string {
  return String(n).padStart(2, "0");
}

export function formatIstDateTime(isoString: string | null | undefined): string {
  if (!isoString) {
    return "Not set";
  }
  const ms = Date.parse(isoString);
  if (!Number.isFinite(ms)) {
    return "Invalid timestamp";
  }
  return `${istDateTimeFormatter.format(new Date(ms))} ${IST_LABEL}`;
}

export function formatIstDate(isoString: string | null | undefined): string {
  if (!isoString) {
    return "Not set";
  }
  const ms = Date.parse(isoString);
  if (!Number.isFinite(ms)) {
    return "Invalid date";
  }
  return `${istDateFormatter.format(new Date(ms))} IST`;
}

/**
 * Parse a `datetime-local` value (`YYYY-MM-DDTHH:mm` or `YYYY-MM-DDTHH:mm:ss`)
 * strictly as Asia/Kolkata (UTC+05:30), independent of the browser/OS timezone,
 * and return a canonical UTC ISO-8601 string ending in `Z`.
 */
export function parseIstInputToUtcIso(localValue: string): string | null {
  const trimmed = localValue.trim();
  const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2}))?$/.exec(
    trimmed,
  );
  if (!match) {
    return null;
  }

  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  const hour = Number(match[4]);
  const minute = Number(match[5]);
  const second = match[6] ? Number(match[6]) : 0;

  if (
    month < 1 ||
    month > 12 ||
    day < 1 ||
    day > 31 ||
    hour < 0 ||
    hour > 23 ||
    minute < 0 ||
    minute > 59 ||
    second < 0 ||
    second > 59
  ) {
    return null;
  }

  const utcAsIfIstMs = Date.UTC(year, month - 1, day, hour, minute, second, 0);
  const check = new Date(utcAsIfIstMs);
  if (
    check.getUTCFullYear() !== year ||
    check.getUTCMonth() !== month - 1 ||
    check.getUTCDate() !== day ||
    check.getUTCHours() !== hour ||
    check.getUTCMinutes() !== minute ||
    check.getUTCSeconds() !== second
  ) {
    return null;
  }

  const actualUtcMs = utcAsIfIstMs - IST_OFFSET_MS;
  return new Date(actualUtcMs).toISOString();
}

/**
 * Convert a UTC ISO timestamp into an `YYYY-MM-DDTHH:mm` value in IST
 * suitable for `<input type="datetime-local">`, independent of host TZ.
 */
export function formatIstInputValue(utcIso: string | null | undefined): string {
  if (!utcIso) {
    return "";
  }
  const utcMs = Date.parse(utcIso);
  if (!Number.isFinite(utcMs)) {
    return "";
  }
  const shifted = new Date(utcMs + IST_OFFSET_MS);
  const yyyy = shifted.getUTCFullYear();
  const mm = pad2(shifted.getUTCMonth() + 1);
  const dd = pad2(shifted.getUTCDate());
  const hh = pad2(shifted.getUTCHours());
  const min = pad2(shifted.getUTCMinutes());
  return `${yyyy}-${mm}-${dd}T${hh}:${min}`;
}

export function isFutureIstInput(
  localValue: string,
  nowMs: number = Date.now(),
): boolean {
  const utcIso = parseIstInputToUtcIso(localValue);
  if (!utcIso) {
    return false;
  }
  const parsedMs = Date.parse(utcIso);
  return Number.isFinite(parsedMs) && parsedMs > nowMs;
}

export function defaultFutureIstInput(hoursAhead: number = 24): string {
  const targetUtc = new Date(Date.now() + hoursAhead * 60 * 60 * 1000);
  return formatIstInputValue(targetUtc.toISOString());
}

export function isAuditOverdue(
  audit: {
    status: AuditStatus | string;
    due_at: string;
    active_retake_due_at?: string | null;
    is_overdue?: boolean | null;
  },
  nowMs: number = Date.now(),
): boolean {
  if (typeof audit.is_overdue === "boolean") {
    return audit.is_overdue;
  }
  if (!ACTIVE_DEADLINE_STATUSES.has(audit.status)) {
    return false;
  }
  const effectiveDue =
    audit.status === "retake_requested" && audit.active_retake_due_at
      ? audit.active_retake_due_at
      : audit.due_at;
  const dueMs = Date.parse(effectiveDue);
  if (!Number.isFinite(dueMs)) {
    return false;
  }
  return nowMs > dueMs;
}
