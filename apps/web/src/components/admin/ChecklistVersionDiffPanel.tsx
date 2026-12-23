"use client";

import { useEffect, useState } from "react";
import { GitDiff } from "@phosphor-icons/react";
import { listAdminChecklists } from "@/lib/api";
import { getChecklistVersionDiff } from "@/lib/api-b3";
import type { ChecklistVersionDiffDto } from "@/lib/contracts-b3";
import { ErrorAlert } from "@/components/ui/ErrorAlert";
import { StatusBadge } from "@/components/ui/StatusBadge";

export function ChecklistVersionDiffPanel({
  checklistId,
  currentVersion,
}: {
  checklistId: string;
  currentVersion: string;
}) {
  const [versions, setVersions] = useState<string[]>([]);
  const [compareTo, setCompareTo] = useState("");
  const [diff, setDiff] = useState<ChecklistVersionDiffDto | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    void listAdminChecklists({ page: 1, page_size: 100, search: checklistId }, { signal: controller.signal }).then((res) => {
      if (controller.signal.aborted || res.kind !== "ok") {
        return;
      }
      const match = res.payload.items.find((c) => c.checklist_id === checklistId);
      if (!match) {
        return;
      }
      const others = match.versions
        .map((v) => v.version)
        .filter((v) => v !== currentVersion);
      setVersions(others);
      if (others.length > 0) {
        setCompareTo((prev) => prev || others[0]);
      }
    });
    return () => controller.abort();
  }, [checklistId, currentVersion]);

  const handleCompare = async () => {
    if (!compareTo || busy) {
      return;
    }
    setBusy(true);
    setError(null);
    const res = await getChecklistVersionDiff(checklistId, currentVersion, compareTo);
    setBusy(false);
    if (res.kind === "ok") {
      setDiff(res.payload);
      return;
    }
    setError(res.message);
  };

  if (versions.length === 0) {
    return null;
  }

  return (
    <section
      aria-label="Checklist version comparison"
      className="space-y-3 rounded-lg border border-slate-200 bg-white p-4 shadow-xs"
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <GitDiff size={17} weight="bold" className="text-slate-600" aria-hidden="true" />
          <div>
            <h2 className="text-sm font-semibold text-slate-900">
              Compare Version Diff
            </h2>
            <p className="text-xs text-slate-600">
              Compare v{currentVersion} against another version of {checklistId}.
            </p>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <label className="inline-flex items-center gap-1.5 text-xs text-slate-700">
            <span>Base version</span>
            <select
              value={compareTo}
              onChange={(e) => setCompareTo(e.target.value)}
              className="min-h-[34px] rounded-md border border-slate-300 bg-white px-2.5 py-1 font-mono text-xs text-slate-900"
            >
              {versions.map((v) => (
                <option key={v} value={v}>
                  v{v}
                </option>
              ))}
            </select>
          </label>
          <button
            type="button"
            disabled={busy || !compareTo}
            onClick={() => void handleCompare()}
            className="inline-flex min-h-[34px] items-center rounded-md border border-slate-300 bg-white px-3 py-1 text-xs font-medium text-slate-800 hover:bg-slate-50 disabled:opacity-50"
          >
            {busy ? "Comparing..." : "Compare"}
          </button>
        </div>
      </div>

      {error && <ErrorAlert message={error} />}

      {diff && (
        <div className="space-y-3">
          <div className="flex flex-wrap gap-3 text-xs font-mono tabular-nums">
            <span className="rounded border border-emerald-200 bg-emerald-50 px-2 py-0.5 text-emerald-800">
              +{diff.added_count} added
            </span>
            <span className="rounded border border-amber-200 bg-amber-50 px-2 py-0.5 text-amber-900">
              ~{diff.modified_count} modified
            </span>
            <span className="rounded border border-rose-200 bg-rose-50 px-2 py-0.5 text-rose-800">
              -{diff.removed_count} removed
            </span>
          </div>
          {diff.items.length === 0 ? (
            <p className="text-xs text-slate-600">
              No structural rule differences between v{diff.base_version} and v{diff.target_version}.
            </p>
          ) : (
            <ul className="divide-y divide-slate-200 rounded-md border border-slate-200 text-xs">
              {diff.items.map((it) => (
                <li
                  key={`${it.change_type}-${it.rule_id}`}
                  className="flex flex-wrap items-center justify-between gap-2 px-3 py-2"
                >
                  <div className="flex items-center gap-2">
                    <StatusBadge
                      tone={
                        it.change_type === "added"
                          ? "success"
                          : it.change_type === "removed"
                            ? "danger"
                            : "warning"
                      }
                      label={it.change_type}
                    />
                    <span className="font-mono font-medium text-slate-900">
                      {it.rule_id}
                    </span>
                  </div>
                  {it.changed_fields.length > 0 && (
                    <span className="font-mono text-slate-600">
                      {it.changed_fields.join(", ")}
                    </span>
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </section>
  );
}
