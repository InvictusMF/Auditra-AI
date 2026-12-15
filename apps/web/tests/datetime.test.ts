import assert from "node:assert/strict";
import { describe, it } from "node:test";
import {
  formatIstDateTime,
  formatIstInputValue,
  isAuditOverdue,
  isFutureIstInput,
  parseIstInputToUtcIso,
} from "../src/lib/datetime";

describe("IST (Asia/Kolkata) datetime helpers", () => {
  it("formats UTC ISO timestamps in Asia/Kolkata with explicit IST (Asia/Kolkata) label", () => {
    // 2026-12-18T19:00:00Z -> +05:30 = 2026-12-19 00:30 IST (cross-day boundary)
    const formatted = formatIstDateTime("2026-12-18T19:00:00Z");
    assert.ok(formatted.includes("19"), `Expected day 19 in ${formatted}`);
    assert.ok(formatted.includes("IST (Asia/Kolkata)"), `Expected IST label in ${formatted}`);

    // Invalid timestamp returns fallback cleanly
    assert.equal(formatIstDateTime("not-a-date"), "Invalid timestamp");
  });

  it("converts datetime-local string as IST (+05:30) to UTC ISO ending with Z regardless of host TZ", () => {
    // 2026-12-19T00:30 in IST is 2026-12-18T19:00:00.000Z (crosses day backward in UTC)
    const utcIso = parseIstInputToUtcIso("2026-12-19T00:30");
    assert.equal(utcIso, "2026-12-18T19:00:00.000Z");
    assert.ok(utcIso?.endsWith("Z"));

    // 2026-12-15T14:30 IST -> 2026-12-15T09:00:00.000Z
    assert.equal(parseIstInputToUtcIso("2026-12-15T14:30"), "2026-12-15T09:00:00.000Z");

    // Reject impossible calendar date like Feb 30
    assert.equal(parseIstInputToUtcIso("2026-02-30T10:00"), null);
    assert.equal(parseIstInputToUtcIso("invalid"), null);
    assert.equal(parseIstInputToUtcIso(""), null);
  });

  it("round-trips UTC ISO to IST datetime-local input value", () => {
    const inputVal = formatIstInputValue("2026-12-18T19:00:00Z");
    assert.equal(inputVal, "2026-12-19T00:30");
    assert.equal(parseIstInputToUtcIso(inputVal), "2026-12-18T19:00:00.000Z");
  });

  it("validates strictly future deadlines against reference nowMs", () => {
    const nowMs = Date.parse("2026-12-15T09:00:00Z"); // 14:30 IST
    assert.equal(isFutureIstInput("2026-12-15T14:30", nowMs), false);
    assert.equal(isFutureIstInput("2026-12-15T14:29", nowMs), false);
    assert.equal(isFutureIstInput("2026-12-15T14:31", nowMs), true);
    assert.equal(isFutureIstInput("bad-value", nowMs), false);
  });

  it("derives overdue status only for assigned, in_progress, and retake_requested after active deadline", () => {
    const nowMs = Date.parse("2026-12-18T18:01:00Z");

    // Past due_at in active dealer statuses -> overdue
    assert.equal(
      isAuditOverdue(
        {
          status: "assigned",
          due_at: "2026-12-18T18:00:00Z",
          active_retake_due_at: null,
        },
        nowMs,
      ),
      true,
    );
    assert.equal(
      isAuditOverdue(
        {
          status: "in_progress",
          due_at: "2026-12-18T18:00:00Z",
        },
        nowMs,
      ),
      true,
    );

    // Retake requested uses active_retake_due_at when present
    assert.equal(
      isAuditOverdue(
        {
          status: "retake_requested",
          due_at: "2026-12-18T18:00:00Z",
          active_retake_due_at: "2026-12-19T18:00:00Z",
        },
        nowMs,
      ),
      false,
    );
    assert.equal(
      isAuditOverdue(
        {
          status: "retake_requested",
          due_at: "2026-12-18T18:00:00Z",
          active_retake_due_at: "2026-12-18T17:00:00Z",
        },
        nowMs,
      ),
      true,
    );

    // Submitted / in_review / resubmitted / review_completed are never overdue by fallback
    for (const status of [
      "submitted",
      "in_review",
      "resubmitted",
      "review_completed",
    ] as const) {
      assert.equal(
        isAuditOverdue(
          {
            status,
            due_at: "2026-12-18T18:00:00Z",
          },
          nowMs,
        ),
        false,
      );
    }

    // Server-provided boolean is_overdue is honored when present
    assert.equal(
      isAuditOverdue(
        {
          status: "submitted",
          due_at: "2026-12-18T18:00:00Z",
          is_overdue: true,
        },
        nowMs,
      ),
      true,
    );
  });
});
