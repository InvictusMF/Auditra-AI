"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ListChecks, Plus } from "@phosphor-icons/react";
import { AppShell } from "@/components/shell/AppShell";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorAlert } from "@/components/ui/ErrorAlert";
import { FormField, INPUT_BASE_CLASS } from "@/components/ui/FormField";
import { TableSkeleton, WorkspaceSkeleton } from "@/components/ui/Skeleton";
import { ChecklistStatusBadge } from "@/components/ui/StatusBadge";
import {
  createAdminChecklistDraft,
  listAdminChecklists,
} from "@/lib/api";
import { useRoleGuard } from "@/lib/auth-context";
import type { ChecklistDto, PaginatedResponse } from "@/lib/contracts-b2";
import { formatIstDateTime } from "@/lib/datetime";

export default function AdminChecklistsPage() {
  const router = useRouter();
  const { ready, account } = useRoleGuard(["ADMIN"]);

  const [page, setPage] = useState(1);
  const [data, setData] = useState<PaginatedResponse<ChecklistDto> | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [createOpen, setCreateOpen] = useState(false);
  const [checklistId, setChecklistId] = useState("");
  const [version, setVersion] = useState("1.0.0");
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);

  const loadChecklists = useCallback(async () => {
    setLoading(true);
    setError(null);
    const res = await listAdminChecklists({ page, page_size: 20 });
    setLoading(false);
    if (res.kind === "ok") {
      setData(res.payload);
      return;
    }
    if (res.kind === "http_error" && res.httpStatus === 401) {
      return;
    }
    setError(res.message);
  }, [page]);

  useEffect(() => {
    if (ready) {
      void loadChecklists();
    }
  }, [loadChecklists, ready]);

  const handleCreateDraft = async () => {
    if (creating) {
      return;
    }
    if (!title.trim() || !version.trim()) {
      setCreateError("Checklist title and version (e.g. 1.0.0) are required.");
      return;
    }

    setCreating(true);
    setCreateError(null);

    const res = await createAdminChecklistDraft({
      checklist_id: checklistId.trim() || undefined,
      version: version.trim(),
      title: title.trim(),
      description: description.trim() || null,
    });
    setCreating(false);

    if (res.kind === "ok") {
      setCreateOpen(false);
      router.push(
        `/admin/checklists/${encodeURIComponent(res.payload.checklist_id)}/versions/${encodeURIComponent(res.payload.version)}`,
      );
      return;
    }
    setCreateError(res.message);
  };

  if (!ready || !account) {
    return (
      <main className="mx-auto max-w-6xl px-4 py-10">
        <WorkspaceSkeleton label="Verifying administrator session" />
      </main>
    );
  }

  return (
    <AppShell
      title="Inspection Checklists"
      subtitle="Build draft inspection checklists, attach private reference standards, and publish immutable versions."
      breadcrumbs={[
        { label: "Overview", href: "/admin" },
        { label: "Checklists" },
      ]}
      actions={
        <div className="flex flex-wrap items-center gap-2">
          <Link
            href="/admin/checklists/import"
            className="inline-flex min-h-[40px] items-center rounded-md border border-slate-300 bg-white px-3.5 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
          >
            Import Template (.xlsx)
          </Link>
          <button
            type="button"
            onClick={() => {
              setCreateError(null);
              setCreateOpen(true);
            }}
            className="inline-flex min-h-[40px] items-center gap-2 rounded-md bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700"
          >
            <Plus size={16} weight="bold" aria-hidden="true" />
            <span>New Draft Checklist</span>
          </button>
        </div>
      }
    >
      {loading && <TableSkeleton rows={4} label="Loading checklists" />}

      {!loading && error && (
        <ErrorAlert
          title="Unable to load checklists"
          message={error}
          onRetry={() => void loadChecklists()}
        />
      )}

      {!loading && !error && data && data.items.length === 0 && (
        <EmptyState
          title="No checklists created yet"
          description="Create your first draft checklist version to configure inspection rules and reference images."
          icon={<ListChecks size={22} weight="bold" aria-hidden="true" />}
          action={
            <button
              type="button"
              onClick={() => setCreateOpen(true)}
              className="inline-flex min-h-[40px] items-center gap-2 rounded-md bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700"
            >
              <Plus size={16} weight="bold" aria-hidden="true" />
              <span>Create Draft Checklist</span>
            </button>
          }
        />
      )}

      {!loading && !error && data && data.items.length > 0 && (
        <div className="space-y-4">
          {data.items.map((chk) => (
            <section
              key={chk.checklist_id}
              className="overflow-hidden rounded-lg border border-slate-200 bg-white shadow-xs"
            >
              <div className="border-b border-slate-200 px-5 py-4">
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <h2 className="text-base font-semibold text-slate-900">
                    {chk.title}
                  </h2>
                  <code className="font-mono text-xs text-slate-500">
                    {chk.checklist_id}
                  </code>
                </div>
                {chk.description && (
                  <p className="mt-1 text-sm text-slate-600">{chk.description}</p>
                )}
              </div>

              <ul className="divide-y divide-slate-200">
                {chk.versions.map((ver) => (
                  <li
                    key={`${ver.checklist_id}-${ver.version}`}
                    className="flex flex-col gap-3 px-5 py-3.5 sm:flex-row sm:items-center sm:justify-between"
                  >
                    <div className="min-w-0 space-y-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-mono text-sm font-semibold text-slate-900">
                          v{ver.version}
                        </span>
                        <ChecklistStatusBadge status={ver.status} />
                        <span className="text-xs text-slate-600">
                          {ver.rules.length}{" "}
                          {ver.rules.length === 1 ? "rule" : "rules"}
                        </span>
                      </div>
                      {ver.published_at && (
                        <p className="text-xs text-slate-500">
                          Published {formatIstDateTime(ver.published_at)}
                        </p>
                      )}
                    </div>

                    <Link
                      href={`/admin/checklists/${encodeURIComponent(ver.checklist_id)}/versions/${encodeURIComponent(ver.version)}`}
                      className="inline-flex min-h-[38px] shrink-0 items-center rounded-md border border-slate-300 bg-white px-3.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                    >
                      {ver.status === "draft" ? "Edit Draft" : "Inspect / Clone"}
                    </Link>
                  </li>
                ))}
              </ul>
            </section>
          ))}

          {data.total_pages > 1 && (
            <div className="flex items-center justify-between text-xs text-slate-600">
              <span>
                Page {data.page} of {data.total_pages}
              </span>
              <div className="flex gap-2">
                <button
                  type="button"
                  disabled={page <= 1}
                  onClick={() => setPage((p) => p - 1)}
                  className="rounded-md border border-slate-300 bg-white px-3 py-1.5 disabled:opacity-50"
                >
                  Previous
                </button>
                <button
                  type="button"
                  disabled={page >= data.total_pages}
                  onClick={() => setPage((p) => p + 1)}
                  className="rounded-md border border-slate-300 bg-white px-3 py-1.5 disabled:opacity-50"
                >
                  Next
                </button>
              </div>
            </div>
          )}
        </div>
      )}

      <ConfirmDialog
        open={createOpen}
        title="Create draft checklist"
        description="Draft versions remain editable until explicitly published."
        confirmLabel="Create Draft"
        busy={creating}
        onConfirm={() => void handleCreateDraft()}
        onCancel={() => {
          if (!creating) {
            setCreateOpen(false);
          }
        }}
      >
        <div className="space-y-3">
          {createError && (
            <ErrorAlert title="Unable to create draft" message={createError} />
          )}
          <FormField
            id="chk-id"
            label="Checklist ID slug (optional)"
            helper="Lowercase letters, numbers, and underscores (e.g. chk_electronics_dealer)."
          >
            <input
              id="chk-id"
              type="text"
              value={checklistId}
              onChange={(e) => setChecklistId(e.target.value)}
              placeholder="chk_electronics_dealer"
              disabled={creating}
              className={`${INPUT_BASE_CLASS} font-mono`}
            />
          </FormField>
          <FormField id="chk-ver" label="Initial version" required>
            <input
              id="chk-ver"
              type="text"
              value={version}
              onChange={(e) => setVersion(e.target.value)}
              placeholder="1.0.0"
              disabled={creating}
              className={`${INPUT_BASE_CLASS} font-mono`}
            />
          </FormField>
          <FormField id="chk-title" label="Title" required>
            <input
              id="chk-title"
              type="text"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="Electronics Retail Audit V2"
              disabled={creating}
              className={INPUT_BASE_CLASS}
            />
          </FormField>
          <FormField id="chk-desc" label="Description">
            <textarea
              id="chk-desc"
              rows={3}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              disabled={creating}
              className={INPUT_BASE_CLASS}
            />
          </FormField>
        </div>
      </ConfirmDialog>
    </AppShell>
  );
}
