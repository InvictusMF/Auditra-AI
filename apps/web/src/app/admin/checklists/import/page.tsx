"use client";

import { useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  CheckCircle,
  FileXls,
  UploadSimple,
  Warning,
} from "@phosphor-icons/react";
import {
  commitChecklistImport,
  previewChecklistImport,
} from "@/lib/api-b3";
import { useRoleGuard } from "@/lib/auth-context";
import type { ChecklistImportPreviewDto } from "@/lib/contracts-b3";
import { AppShell } from "@/components/shell/AppShell";
import { ErrorAlert } from "@/components/ui/ErrorAlert";
import { FormField } from "@/components/ui/FormField";
import {
  SeverityBadge,
  StatusBadge,
  VerificationModeBadge,
} from "@/components/ui/StatusBadge";

const ADMIN_ROLES = ["ADMIN"] as const;

export default function AdminChecklistImportPage() {
  const { ready } = useRoleGuard(ADMIN_ROLES);
  const router = useRouter();

  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<ChecklistImportPreviewDto | null>(null);
  const [checklistId, setChecklistId] = useState("");
  const [version, setVersion] = useState("1.0.0");
  const [title, setTitle] = useState("Dealership Compliance Checklist v3");
  const [description, setDescription] = useState("");
  const [allowDuplicate, setAllowDuplicate] = useState(false);

  const [isPreviewing, setIsPreviewing] = useState(false);
  const [isCommitting, setIsCommitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  if (!ready) {
    return null;
  }

  const handleFileChange = (file: File | null) => {
    setSelectedFile(file);
    setPreview(null);
    setError(null);
    setNotice(null);
    if (file) {
      const baseName = file.name.replace(/\.[^.]+$/, "").replace(/[_-]+/g, " ").trim();
      if (baseName) {
        setTitle(baseName);
      }
    }
  };

  const handleDryRunPreview = async () => {
    if (!selectedFile || isPreviewing) {
      return;
    }
    setIsPreviewing(true);
    setError(null);
    setNotice(null);
    const res = await previewChecklistImport(selectedFile);
    setIsPreviewing(false);
    if (res.kind === "ok") {
      setPreview(res.payload);
      setNotice(
        res.payload.valid
          ? "Dry-run preview completed with zero database writes. Review warnings and unresolved items before committing."
          : "Dry-run preview found validation blockers. Fix the flagged rows and re-preview before importing.",
      );
      return;
    }
    setError(res.message);
  };

  const handleCommit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedFile || !preview || !preview.valid || isCommitting) {
      return;
    }
    setIsCommitting(true);
    setError(null);
    setNotice(null);
    const res = await commitChecklistImport({
      file: selectedFile,
      checklistId: checklistId.trim() || undefined,
      version: version.trim(),
      title: title.trim(),
      description: description.trim() || undefined,
      allowDuplicateFingerprint: allowDuplicate,
    });
    setIsCommitting(false);
    if (res.kind === "ok") {
      router.push(
        `/admin/checklists/${encodeURIComponent(res.payload.checklist_id)}/versions/${encodeURIComponent(res.payload.version)}`,
      );
      return;
    }
    setError(res.message);
  };

  const canCommit =
    Boolean(selectedFile) &&
    Boolean(preview?.valid) &&
    version.trim().length > 0 &&
    title.trim().length > 0 &&
    (!preview?.already_imported || allowDuplicate);

  return (
    <AppShell
      title="Import Checklist Template"
      subtitle="Run a private dry-run preview on an Excel (.xlsx) workbook to verify groups, focus areas, sparse question IDs, weights, and unresolved answer types before creating a draft."
      breadcrumbs={[
        { label: "Admin", href: "/admin" },
        { label: "Checklists", href: "/admin/checklists" },
        { label: "Import Template" },
      ]}
      actions={
        <Link
          href="/admin/checklists"
          className="inline-flex min-h-[40px] items-center rounded-md border border-slate-300 bg-white px-3.5 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
        >
          Back to Checklists
        </Link>
      }
    >
      {error && <ErrorAlert message={error} />}
      {notice && (
        <div
          role="status"
          className="flex items-start gap-2 rounded-md border border-blue-200 bg-blue-50 px-4 py-3 text-sm text-blue-900"
        >
          <CheckCircle size={18} weight="bold" className="mt-0.5 shrink-0" aria-hidden="true" />
          <span>{notice}</span>
        </div>
      )}

      {/* Upload & Dry-Run Panel */}
      <section className="rounded-lg border border-slate-200 bg-white p-5 shadow-xs">
        <div className="flex flex-col gap-4 md:flex-row md:items-center md:justify-between">
          <div className="min-w-0 flex-1 space-y-2">
            <label
              htmlFor="template-xlsx-input"
              className="block text-sm font-medium text-slate-900"
            >
              Checklist workbook (.xlsx)
            </label>
            <input
              id="template-xlsx-input"
              type="file"
              accept=".xlsx,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
              onChange={(e) => handleFileChange(e.target.files?.[0] ?? null)}
              className="block w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 file:mr-3 file:rounded file:border-0 file:bg-slate-100 file:px-3 file:py-1.5 file:text-xs file:font-medium file:text-slate-800 hover:file:bg-slate-200"
            />
            <p className="text-xs text-slate-600">
              Preview is strictly read-only. Source dotted IDs (for example 1.1, 1.10, 4.2) are preserved verbatim.
            </p>
          </div>
          <button
            type="button"
            disabled={!selectedFile || isPreviewing}
            onClick={() => void handleDryRunPreview()}
            className="inline-flex min-h-[42px] shrink-0 items-center justify-center gap-2 rounded-md bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-50"
          >
            <FileXls size={18} weight="bold" aria-hidden="true" />
            <span>{isPreviewing ? "Running preview..." : "Run Dry-Run Preview"}</span>
          </button>
        </div>
      </section>

      {preview && (
        <>
          {/* Coverage Summary */}
          <section
            aria-label="Import coverage summary"
            className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-5"
          >
            <div className="rounded-lg border border-slate-200 bg-white p-4">
              <p className="text-xs font-medium text-slate-600">Groups</p>
              <p className="mt-1 font-mono text-2xl font-semibold tabular-nums text-slate-900">
                {preview.group_count}
              </p>
            </div>
            <div className="rounded-lg border border-slate-200 bg-white p-4">
              <p className="text-xs font-medium text-slate-600">Focus Areas</p>
              <p className="mt-1 font-mono text-2xl font-semibold tabular-nums text-slate-900">
                {preview.focus_area_count}
              </p>
            </div>
            <div className="rounded-lg border border-slate-200 bg-white p-4">
              <p className="text-xs font-medium text-slate-600">Questions</p>
              <p className="mt-1 font-mono text-2xl font-semibold tabular-nums text-slate-900">
                {preview.question_count}
              </p>
            </div>
            <div className="rounded-lg border border-slate-200 bg-white p-4">
              <p className="text-xs font-medium text-slate-600">Confirmed Types</p>
              <p className="mt-1 font-mono text-2xl font-semibold tabular-nums text-emerald-700">
                {preview.confirmed_answer_type_count}
              </p>
            </div>
            <div className="rounded-lg border border-slate-200 bg-white p-4">
              <p className="text-xs font-medium text-slate-600">Unresolved Blockers</p>
              <p
                className={`mt-1 font-mono text-2xl font-semibold tabular-nums ${
                  preview.unresolved_answer_type_count > 0
                    ? "text-amber-700"
                    : "text-slate-900"
                }`}
              >
                {preview.unresolved_answer_type_count}
              </p>
            </div>
          </section>

          {/* Errors & Warnings */}
          {preview.row_errors.length > 0 && (
            <section className="rounded-lg border border-rose-200 bg-rose-50 p-4">
              <h2 className="flex items-center gap-2 text-sm font-semibold text-rose-900">
                <Warning size={17} weight="bold" aria-hidden="true" />
                <span>Row validation errors ({preview.row_errors.length})</span>
              </h2>
              <ul className="mt-2 space-y-1 text-xs text-rose-900">
                {preview.row_errors.map((err, idx) => (
                  <li key={`${err.code}-${idx}`} className="font-mono">
                    Row {err.row_number}
                    {err.column ? ` · ${err.column}` : ""} [{err.code}]:{" "}
                    <span className="font-sans">{err.message}</span>
                  </li>
                ))}
              </ul>
            </section>
          )}

          {preview.warnings.length > 0 && (
            <section className="rounded-lg border border-amber-300 bg-amber-50 p-4">
              <h2 className="flex items-center gap-2 text-sm font-semibold text-amber-950">
                <Warning size={17} weight="bold" aria-hidden="true" />
                <span>Publish warnings ({preview.warnings.length})</span>
              </h2>
              <p className="mt-1 text-xs text-amber-900">
                Draft import can proceed with unresolved answer types, but immutable publication stays blocked until an Admin confirms each flagged row.
              </p>
              <ul className="mt-2 space-y-1 text-xs text-amber-950">
                {preview.warnings.map((w, idx) => (
                  <li key={`${w.code}-${idx}`}>
                    {w.row_number > 0 ? `Row ${w.row_number}: ` : ""}
                    {w.message}
                  </li>
                ))}
              </ul>
            </section>
          )}

          {/* Parsed Rows Preview Table */}
          <section className="overflow-hidden rounded-lg border border-slate-200 bg-white shadow-xs">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 px-4 py-3">
              <h2 className="text-sm font-semibold text-slate-900">
                Parsed Question Mapping
              </h2>
              <span className="font-mono text-xs text-slate-500">
                Fingerprint: {preview.source_fingerprint.slice(0, 12)}…
              </span>
            </div>
            <div className="overflow-x-auto">
              <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
                <caption className="sr-only">Parsed rows from {preview.source_filename}</caption>
                <thead className="bg-slate-50 font-semibold text-slate-600">
                  <tr>
                    <th scope="col" className="px-3 py-2">Source ID</th>
                    <th scope="col" className="px-3 py-2">Stable Key</th>
                    <th scope="col" className="px-3 py-2">Group / Focus</th>
                    <th scope="col" className="px-3 py-2">Title & Required View</th>
                    <th scope="col" className="px-3 py-2">Mode</th>
                    <th scope="col" className="px-3 py-2">Answer Type</th>
                    <th scope="col" className="px-3 py-2 text-right">Weight</th>
                    <th scope="col" className="px-3 py-2">Severity</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-200 bg-white">
                  {preview.rules.map((r) => (
                    <tr
                      key={r.rule_id}
                      className={
                        r.answer_type_status === "needs_human_confirmation"
                          ? "bg-amber-50/60"
                          : ""
                      }
                    >
                      <td className="px-3 py-2.5 font-mono font-semibold text-slate-900">
                        {r.source_question_id}
                      </td>
                      <td className="px-3 py-2.5 font-mono text-slate-700">
                        {r.stable_key}
                      </td>
                      <td className="px-3 py-2.5 text-slate-700">
                        <span className="font-medium text-slate-900">
                          {r.source_group_id}
                        </span>{" "}
                        / {r.source_focus_id}
                      </td>
                      <td className="px-3 py-2.5 max-w-xs">
                        <p className="font-medium text-slate-900">{r.title}</p>
                        <p className="mt-0.5 text-[11px] text-slate-600">
                          {r.required_view}
                        </p>
                      </td>
                      <td className="px-3 py-2.5">
                        <VerificationModeBadge mode={r.verification_mode} />
                      </td>
                      <td className="px-3 py-2.5">
                        <StatusBadge
                          tone={
                            r.answer_type_status === "confirmed"
                              ? "success"
                              : "warning"
                          }
                          label={
                            r.answer_type_status === "confirmed"
                              ? "Confirmed"
                              : "Needs Confirmation"
                          }
                        />
                      </td>
                      <td className="px-3 py-2.5 text-right font-mono tabular-nums text-slate-900">
                        {r.weight}
                      </td>
                      <td className="px-3 py-2.5">
                        <SeverityBadge severity={r.severity} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          {/* Commit Form */}
          <form
            onSubmit={(e) => void handleCommit(e)}
            className="space-y-4 rounded-lg border border-slate-200 bg-white p-5 shadow-xs"
          >
            <h2 className="text-base font-semibold text-slate-900">
              Commit Draft Version
            </h2>
            {preview.already_imported && (
              <div className="rounded-md border border-amber-300 bg-amber-50 p-3 text-xs text-amber-950">
                <p className="font-semibold">
                  This workbook fingerprint was previously imported
                  {preview.existing_checklist_id
                    ? ` as ${preview.existing_checklist_id} v${preview.existing_version ?? ""}`
                    : ""}
                  .
                </p>
                <label className="mt-2 inline-flex items-center gap-2 font-medium">
                  <input
                    type="checkbox"
                    checked={allowDuplicate}
                    onChange={(e) => setAllowDuplicate(e.target.checked)}
                    className="h-4 w-4 rounded border-slate-300 text-blue-600"
                  />
                  <span>Explicitly allow duplicate fingerprint import</span>
                </label>
              </div>
            )}

            <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
              <FormField label="Checklist ID (optional)" id="import-cid" helper="Leave blank to generate a new ID">
                <input
                  id="import-cid"
                  type="text"
                  value={checklistId}
                  onChange={(e) => setChecklistId(e.target.value)}
                  placeholder="chk_dealership_v3"
                  className="w-full rounded-md border border-slate-300 px-3 py-2 text-sm text-slate-900"
                />
              </FormField>
              <FormField label="Draft Version" id="import-version" required>
                <input
                  id="import-version"
                  type="text"
                  required
                  value={version}
                  onChange={(e) => setVersion(e.target.value)}
                  className="w-full rounded-md border border-slate-300 px-3 py-2 font-mono text-sm text-slate-900"
                />
              </FormField>
              <FormField label="Title" id="import-title" required>
                <input
                  id="import-title"
                  type="text"
                  required
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                  className="w-full rounded-md border border-slate-300 px-3 py-2 text-sm text-slate-900"
                />
              </FormField>
            </div>
            <FormField label="Description (optional)" id="import-desc">
              <textarea
                id="import-desc"
                rows={2}
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                className="w-full rounded-md border border-slate-300 px-3 py-2 text-sm text-slate-900"
              />
            </FormField>
            <div className="flex justify-end">
              <button
                type="submit"
                disabled={!canCommit || isCommitting}
                className="inline-flex min-h-[42px] items-center gap-2 rounded-md bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-50"
              >
                <UploadSimple size={17} weight="bold" aria-hidden="true" />
                <span>
                  {isCommitting ? "Creating draft..." : "Import as Draft Version"}
                </span>
              </button>
            </div>
          </form>
        </>
      )}
    </AppShell>
  );
}
