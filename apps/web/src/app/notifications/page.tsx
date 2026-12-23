"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { Bell, Check } from "@phosphor-icons/react";
import { listNotifications, markNotificationRead } from "@/lib/api-b3";
import { resolveNotificationHref } from "@/lib/audit-b3-helpers";
import { useRoleGuard } from "@/lib/auth-context";
import type { NotificationsListDto } from "@/lib/contracts-b3";
import { formatIstDateTime } from "@/lib/datetime";
import { AppShell } from "@/components/shell/AppShell";
import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorAlert } from "@/components/ui/ErrorAlert";
import { TableSkeleton, WorkspaceSkeleton } from "@/components/ui/Skeleton";
import { NotificationPriorityBadge } from "@/components/ui/StatusBadge";

const ALL_ROLES = ["ADMIN", "AUDITOR", "DEALER"] as const;

export default function NotificationsPage() {
  const { ready, account } = useRoleGuard(ALL_ROLES);
  const [unreadOnly, setUnreadOnly] = useState(false);
  const [data, setData] = useState<NotificationsListDto | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);

  const loadInbox = useCallback(
    async (signal?: AbortSignal) => {
      const res = await listNotifications(
        { unread_only: unreadOnly, limit: 100, offset: 0 },
        { signal },
      );
      if (signal?.aborted) {
        return;
      }
      if (res.kind === "ok") {
        setData(res.payload);
        setError(null);
      } else if (!(res.kind === "network_error" && res.aborted)) {
        setError(res.message);
      }
    },
    [unreadOnly],
  );

  useEffect(() => {
    if (!ready) {
      return;
    }
    const controller = new AbortController();
    void loadInbox(controller.signal);
    return () => controller.abort();
  }, [loadInbox, ready]);

  const handleMarkRead = async (notificationId: string) => {
    if (busyId) {
      return;
    }
    setBusyId(notificationId);
    setError(null);
    const res = await markNotificationRead(notificationId);
    setBusyId(null);
    if (res.kind === "ok") {
      await loadInbox();
      return;
    }
    setError(res.message);
  };

  if (!ready || !account) {
    return (
      <main className="mx-auto max-w-6xl px-4 py-10">
        <WorkspaceSkeleton label="Loading notifications" />
      </main>
    );
  }

  return (
    <AppShell
      title="Alert Inbox"
      subtitle="Durable role-scoped lifecycle alerts ordered by unread status, priority, and IST timestamp. Marking read never deletes history."
      breadcrumbs={[{ label: "Alerts" }]}
      actions={
        <div className="flex items-center gap-3">
          {data && (
            <span className="font-mono text-xs tabular-nums text-slate-600">
              {data.unread_count} unread · {data.total} total
            </span>
          )}
          <label className="inline-flex items-center gap-1.5 text-xs font-medium text-slate-700">
            <input
              type="checkbox"
              checked={unreadOnly}
              onChange={(e) => setUnreadOnly(e.target.checked)}
              className="h-4 w-4 rounded border-slate-300 text-blue-600"
            />
            <span>Unread only</span>
          </label>
        </div>
      }
    >
      {error && <ErrorAlert message={error} onRetry={() => void loadInbox()} />}

      {!data ? (
        <TableSkeleton rows={4} />
      ) : data.items.length === 0 ? (
        <EmptyState
          title={unreadOnly ? "No unread alerts" : "No alerts yet"}
          description="Assignment, submission, baseline approval, proof review, and overdue task alerts appear here."
          icon={<Bell size={22} weight="bold" aria-hidden="true" />}
        />
      ) : (
        <ul className="divide-y divide-slate-200 overflow-hidden rounded-lg border border-slate-200 bg-white shadow-xs">
          {data.items.map((notif) => {
            const href = resolveNotificationHref(notif, account.role);
            const isUnread = notif.read_at === null;
            return (
              <li
                key={notif.notification_id}
                className={`flex flex-col gap-3 px-4 py-4 sm:flex-row sm:items-start sm:justify-between ${
                  isUnread ? "bg-blue-50/40" : "bg-white"
                }`}
              >
                <div className="min-w-0 space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <NotificationPriorityBadge priority={notif.priority} />
                    {isUnread && (
                      <span className="rounded bg-blue-600 px-1.5 py-0.5 text-[10px] font-semibold text-white">
                        Unread
                      </span>
                    )}
                    <span className="font-mono text-[11px] text-slate-500">
                      {notif.event_type}
                    </span>
                  </div>
                  <h2 className="text-sm font-semibold text-slate-900">
                    {notif.title}
                  </h2>
                  <p className="text-xs text-slate-700">{notif.body}</p>
                  <time
                    dateTime={notif.created_at}
                    className="block font-mono text-[11px] tabular-nums text-slate-500"
                  >
                    {formatIstDateTime(notif.created_at)}
                  </time>
                </div>

                <div className="flex shrink-0 flex-wrap items-center gap-2">
                  {href && (
                    <Link
                      href={href}
                      className="inline-flex min-h-[34px] items-center rounded-md border border-slate-300 bg-white px-3 py-1 text-xs font-medium text-slate-800 hover:bg-slate-50"
                    >
                      Open Record
                    </Link>
                  )}
                  {isUnread && (
                    <button
                      type="button"
                      disabled={busyId !== null}
                      onClick={() => void handleMarkRead(notif.notification_id)}
                      className="inline-flex min-h-[34px] items-center gap-1 rounded-md bg-blue-600 px-3 py-1 text-xs font-medium text-white hover:bg-blue-700 disabled:opacity-50"
                    >
                      <Check size={13} weight="bold" aria-hidden="true" />
                      <span>{busyId === notif.notification_id ? "Saving..." : "Mark Read"}</span>
                    </button>
                  )}
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </AppShell>
  );
}
