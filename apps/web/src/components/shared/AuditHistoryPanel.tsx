"use client";

import { useEffect, useState } from "react";
import { ClockCounterClockwise } from "@phosphor-icons/react";
import { getAuditHistory } from "@/lib/api";
import type { AuditEventDto } from "@/lib/contracts-b2";
import { formatIstDateTime } from "@/lib/datetime";
import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorAlert } from "@/components/ui/ErrorAlert";
import { TableSkeleton } from "@/components/ui/Skeleton";

export function AuditHistoryPanel({
  auditId,
  refreshKey = 0,
}: {
  auditId: string;
  refreshKey?: number;
}) {
  const [events, setEvents] = useState<AuditEventDto[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    setError(null);
    void getAuditHistory(auditId, { signal: controller.signal }).then((res) => {
      if (controller.signal.aborted) {
        return;
      }
      if (res.kind === "ok") {
        setEvents(res.payload.events);
      } else if (!(res.kind === "network_error" && res.aborted)) {
        setError(res.message);
      }
    });
    return () => controller.abort();
  }, [auditId, refreshKey]);

  if (error) {
    return <ErrorAlert message={error} />;
  }
  if (!events) {
    return <TableSkeleton rows={3} />;
  }
  if (events.length === 0) {
    return (
      <EmptyState
        title="No recorded history events"
        description="Immutable lifecycle events appear here as assignments, submissions, approvals, and task verifications occur."
      />
    );
  }

  return (
    <section
      aria-label="Immutable audit timeline"
      className="rounded-lg border border-slate-200 bg-white shadow-xs"
    >
      <div className="flex items-center justify-between gap-2 border-b border-slate-200 px-4 py-3">
        <div className="flex items-center gap-2">
          <ClockCounterClockwise size={17} weight="bold" className="text-slate-600" aria-hidden="true" />
          <h2 className="text-sm font-semibold text-slate-900">
            Immutable Event History
          </h2>
        </div>
        <span className="font-mono text-xs tabular-nums text-slate-500">
          {events.length} event{events.length === 1 ? "" : "s"}
        </span>
      </div>
      <ol className="divide-y divide-slate-200">
        {events.map((ev) => (
          <li key={ev.event_id} className="flex flex-col gap-1 px-4 py-3 sm:flex-row sm:items-start sm:justify-between">
            <div className="min-w-0 space-y-0.5">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-mono text-xs font-semibold text-slate-800">
                  {ev.event_type}
                </span>
                <span className="rounded border border-slate-200 bg-slate-50 px-1.5 py-0.5 text-[11px] font-medium text-slate-600">
                  {ev.actor_role}
                </span>
              </div>
              {ev.summary && (
                <p className="text-sm text-slate-700">{ev.summary}</p>
              )}
              {ev.actor_name && (
                <p className="text-xs text-slate-500">By {ev.actor_name}</p>
              )}
            </div>
            <time
              dateTime={ev.created_at}
              className="shrink-0 font-mono text-xs tabular-nums text-slate-500"
            >
              {formatIstDateTime(ev.created_at)}
            </time>
          </li>
        ))}
      </ol>
    </section>
  );
}
