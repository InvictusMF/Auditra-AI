"use client";

import { use, useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import {
  ArrowDown,
  ArrowUp,
  Copy,
  Eye,
  FloppyDisk,
  Lock,
  PencilSimple,
  Plus,
  RocketLaunch,
  Trash,
  UploadSimple,
} from "@phosphor-icons/react";
import { ChecklistVersionDiffPanel } from "@/components/admin/ChecklistVersionDiffPanel";
import { AppShell } from "@/components/shell/AppShell";
import { ChecklistRuleCard } from "@/components/shared/ChecklistRuleCard";
import { PrivateImage } from "@/components/shared/PrivateImage";
import { PrivacyClearancePanel } from "@/components/shared/PrivacyClearancePanel";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorAlert } from "@/components/ui/ErrorAlert";
import { FormField, INPUT_BASE_CLASS } from "@/components/ui/FormField";
import { WorkspaceSkeleton } from "@/components/ui/Skeleton";
import {
  ChecklistStatusBadge,
  SeverityBadge,
  StatusBadge,
} from "@/components/ui/StatusBadge";
import {
  addChecklistDraftRule,
  cloneChecklistVersion,
  deleteChecklistDraftRule,
  getAdminChecklistVersion,
  publishChecklistVersion,
  updateAdminChecklistDraft,
  updateChecklistDraftRule,
  uploadRuleReferenceImage,
  type UpsertChecklistRuleInput,
} from "@/lib/api";
import {
  approveChecklistRuleReference,
  resolveChecklistRuleAnswerType,
} from "@/lib/api-b3";
import type { VerificationMode } from "@/lib/contracts-b3";
import { useRoleGuard } from "@/lib/auth-context";
import {
  RULE_SEVERITIES,
  type ChecklistRuleDto,
  type ChecklistVersionDto,
  type RuleSeverity,
} from "@/lib/contracts-b2";
import { formatIstDateTime } from "@/lib/datetime";
import { validateEvidenceFile } from "@/lib/evidence-validation";

const RULE_ID_SLUG_RE = /^[a-z0-9][a-z0-9_]*$/;

function suggestNextVersion(current: string): string {
  const parts = current.split(".");
  if (parts.length === 3 && parts.every((p) => /^\d+$/.test(p))) {
    return `${parts[0]}.${Number(parts[1]) + 1}.0`;
  }
  return `${current}-draft`;
}

export default function ChecklistVersionBuilderPage({
  params,
}: {
  params: Promise<{ checklistId: string; version: string }>;
}) {
  const { checklistId, version } = use(params);
  const router = useRouter();
  const { ready, account } = useRoleGuard(["ADMIN"]);

  const [data, setData] = useState<ChecklistVersionDto | null>(null);
  const [checklistRevision, setChecklistRevision] = useState<number>(1);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionNotice, setActionNotice] = useState<string | null>(null);

  const [viewMode, setViewMode] = useState<"builder" | "preview">("builder");

  // Metadata editing
  const [metaTitle, setMetaTitle] = useState("");
  const [metaDesc, setMetaDesc] = useState("");
  const [savingMeta, setSavingMeta] = useState(false);

  // Rule modal state (create or edit)
  const [ruleDialogOpen, setRuleDialogOpen] = useState(false);
  const [editingRuleId, setEditingRuleId] = useState<string | null>(null);
  const [ruleIdInput, setRuleIdInput] = useState("");
  const [ruleTitle, setRuleTitle] = useState("");
  const [ruleCategory, setRuleCategory] = useState("store_operations");
  const [ruleCriterion, setRuleCriterion] = useState("");
  const [ruleView, setRuleView] = useState("");
  const [ruleWeight, setRuleWeight] = useState("1");
  const [ruleSeverity, setRuleSeverity] = useState<RuleSeverity>("major");
  const [ruleNaEligible, setRuleNaEligible] = useState(false);
  const [ruleRefRequired, setRuleRefRequired] = useState(false);
  const [ruleDialogError, setRuleDialogError] = useState<string | null>(null);
  const [savingRule, setSavingRule] = useState(false);

  // Reference image upload state
  const [uploadingRefRuleId, setUploadingRefRuleId] = useState<string | null>(
    null,
  );

  // Publish / Clone / Delete dialogs
  const [publishOpen, setPublishOpen] = useState(false);
  const [publishing, setPublishing] = useState(false);
  const [cloneOpen, setCloneOpen] = useState(false);
  const [cloneTargetVersion, setCloneTargetVersion] = useState("");
  const [cloning, setCloning] = useState(false);
  const [deleteRuleTarget, setDeleteRuleTarget] = useState<ChecklistRuleDto | null>(
    null,
  );
  const [deletingRule, setDeletingRule] = useState(false);

  const loadVersion = useCallback(async () => {
    setLoading(true);
    setError(null);
    const res = await getAdminChecklistVersion(checklistId, version);
    setLoading(false);
    if (res.kind === "ok") {
      setData(res.payload);
      setChecklistRevision(res.payload.revision ?? 1);
      setMetaTitle(res.payload.title);
      setMetaDesc(res.payload.description ?? "");
      setCloneTargetVersion(suggestNextVersion(res.payload.version));
      return;
    }
    if (res.kind === "http_error" && res.httpStatus === 401) {
      return;
    }
    setError(res.message);
  }, [checklistId, version]);

  useEffect(() => {
    if (ready) {
      void loadVersion();
    }
  }, [loadVersion, ready]);

  const isDraft = data?.status === "draft";

  const handleSaveMetadata = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!data || !isDraft || savingMeta) {
      return;
    }
    if (!metaTitle.trim()) {
      setActionError("Checklist title is required.");
      return;
    }
    setSavingMeta(true);
    setActionError(null);
    setActionNotice(null);

    const res = await updateAdminChecklistDraft(checklistId, version, {
      title: metaTitle,
      description: metaDesc,
    });
    setSavingMeta(false);

    if (res.kind === "ok") {
      setData(res.payload);
      setActionNotice("Draft metadata saved.");
      return;
    }
    if (res.kind === "http_error" && res.code === "CHECKLIST_IMMUTABLE") {
      setActionError(
        "This checklist version is published and immutable (CHECKLIST_IMMUTABLE). Clone a new draft version to make changes.",
      );
      void loadVersion();
      return;
    }
    setActionError(res.message);
  };

  const openAddRule = () => {
    setEditingRuleId(null);
    setRuleIdInput("");
    setRuleTitle("");
    setRuleCategory("store_operations");
    setRuleCriterion("");
    setRuleView("");
    setRuleWeight("1");
    setRuleSeverity("major");
    setRuleNaEligible(false);
    setRuleRefRequired(false);
    setRuleDialogError(null);
    setRuleDialogOpen(true);
  };

  const openEditRule = (rule: ChecklistRuleDto) => {
    setEditingRuleId(rule.rule_id);
    setRuleIdInput(rule.rule_id);
    setRuleTitle(rule.title);
    setRuleCategory(rule.category);
    setRuleCriterion(rule.criterion);
    setRuleView(rule.required_view);
    setRuleWeight(String(rule.weight));
    setRuleSeverity(rule.severity);
    setRuleNaEligible(rule.na_eligible);
    setRuleRefRequired(rule.reference_image_required);
    setRuleDialogError(null);
    setRuleDialogOpen(true);
  };

  const handleSaveRule = async () => {
    if (!data || !isDraft || savingRule) {
      return;
    }
    const slug = ruleIdInput.trim();
    const weightNum = Number(ruleWeight);
    if (!editingRuleId && !RULE_ID_SLUG_RE.test(slug)) {
      setRuleDialogError(
        "Rule ID must be a lowercase slug (letters, digits, underscores, e.g. rule_counter_unobstructed).",
      );
      return;
    }
    if (!ruleTitle.trim() || !ruleCategory.trim() || !ruleCriterion.trim() || !ruleView.trim()) {
      setRuleDialogError("Title, category, observable criterion, and required view are required.");
      return;
    }
    if (!Number.isInteger(weightNum) || weightNum < 1) {
      setRuleDialogError("Weight must be a positive integer (>= 1).");
      return;
    }

    setSavingRule(true);
    setRuleDialogError(null);

    const payload: UpsertChecklistRuleInput = {
      rule_id: slug,
      title: ruleTitle.trim(),
      category: ruleCategory.trim(),
      criterion: ruleCriterion.trim(),
      required_view: ruleView.trim(),
      weight: weightNum,
      severity: ruleSeverity,
      na_eligible: ruleNaEligible,
      reference_image_required: ruleRefRequired,
      display_order: editingRuleId
        ? data.rules.find((r) => r.rule_id === editingRuleId)?.display_order ??
          data.rules.length + 1
        : data.rules.length + 1,
    };

    const res = editingRuleId
      ? await updateChecklistDraftRule(checklistId, version, editingRuleId, payload)
      : await addChecklistDraftRule(checklistId, version, payload);
    setSavingRule(false);

    if (res.kind === "ok") {
      setRuleDialogOpen(false);
      setActionNotice(
        editingRuleId
          ? `Rule ${editingRuleId} updated.`
          : `Rule ${res.payload.rule_id} added.`,
      );
      void loadVersion();
      return;
    }
    setRuleDialogError(res.message);
  };

  const handleMoveRule = async (index: number, direction: -1 | 1) => {
    if (!data || !isDraft) {
      return;
    }
    const targetIdx = index + direction;
    if (targetIdx < 0 || targetIdx >= data.rules.length) {
      return;
    }
    const currentRule = data.rules[index];
    const swapRule = data.rules[targetIdx];
    setActionError(null);

    const res1 = await updateChecklistDraftRule(
      checklistId,
      version,
      currentRule.rule_id,
      { display_order: swapRule.display_order || targetIdx + 1 },
    );
    const res2 = await updateChecklistDraftRule(
      checklistId,
      version,
      swapRule.rule_id,
      { display_order: currentRule.display_order || index + 1 },
    );
    if (res1.kind !== "ok" || res2.kind !== "ok") {
      setActionError("Unable to reorder rules. Reloading authoritative order.");
    }
    void loadVersion();
  };

  const handleReferenceFile = async (ruleId: string, file: File | undefined) => {
    if (!file || !isDraft) {
      return;
    }
    const valid = validateEvidenceFile(file);
    if (!valid.valid) {
      setActionError(valid.error);
      return;
    }
    setUploadingRefRuleId(ruleId);
    setActionError(null);
    setActionNotice(null);

    const res = await uploadRuleReferenceImage({
      checklistId,
      version,
      ruleId,
      file,
    });
    setUploadingRefRuleId(null);

    if (res.kind === "ok") {
      setActionNotice(`Reference image attached to ${ruleId}.`);
      void loadVersion();
      return;
    }
    setActionError(res.message);
  };

  const handleDeleteRule = async () => {
    if (!deleteRuleTarget || deletingRule || !isDraft) {
      return;
    }
    setDeletingRule(true);
    setActionError(null);
    const res = await deleteChecklistDraftRule(
      checklistId,
      version,
      deleteRuleTarget.rule_id,
    );
    setDeletingRule(false);
    setDeleteRuleTarget(null);

    if (res.kind === "ok") {
      setActionNotice(`Rule ${deleteRuleTarget.rule_id} removed.`);
      void loadVersion();
      return;
    }
    setActionError(res.message);
  };

  const handleResolveAnswerType = async (
    ruleId: string,
    verificationMode: VerificationMode,
  ) => {
    if (!data || !isDraft) {
      return;
    }
    setActionError(null);
    setActionNotice(null);
    const res = await resolveChecklistRuleAnswerType({
      checklistId,
      version,
      ruleId,
      verificationMode,
      answerTypeStatus: "confirmed",
      ifMatchRevision: checklistRevision,
    });
    if (res.kind === "ok") {
      if (res.revision !== null) {
        setChecklistRevision(res.revision);
      }
      setActionNotice(`Confirmed answer type '${verificationMode}' for ${ruleId}.`);
      await loadVersion();
      return;
    }
    setActionError(res.message);
    if (res.kind === "http_error" && res.category === "stale_revision") {
      await loadVersion();
    }
  };

  const handleApproveReference = async (rule: ChecklistRuleDto) => {
    if (!data || !isDraft || !rule.reference_image_id) {
      return;
    }
    setActionError(null);
    setActionNotice(null);
    const res = await approveChecklistRuleReference({
      checklistId,
      version,
      ruleId: rule.rule_id,
      referenceImageId: rule.reference_image_id,
      ifMatchRevision: checklistRevision,
    });
    if (res.kind === "ok") {
      if (res.revision !== null) {
        setChecklistRevision(res.revision);
      }
      setActionNotice(`Approved reference image for ${rule.rule_id}.`);
      await loadVersion();
      return;
    }
    setActionError(res.message);
    if (res.kind === "http_error" && res.category === "stale_revision") {
      await loadVersion();
    }
  };

  const unresolvedAnswerTypeRules = (data?.rules ?? []).filter(
    (r) => r.answer_type_status === "needs_human_confirmation",
  );
  const missingRefRules = (data?.rules ?? []).filter(
    (r) => r.reference_image_required && !r.reference_image_id,
  );
  const unapprovedRefRules = (data?.rules ?? []).filter(
    (r) =>
      data?.source_kind === "imported" &&
      r.reference_image_required &&
      Boolean(r.reference_image_id) &&
      !r.reference_approved_at,
  );
  const canPublish =
    Boolean(isDraft) &&
    (data?.rules.length ?? 0) >= 1 &&
    unresolvedAnswerTypeRules.length === 0 &&
    unapprovedRefRules.length === 0 &&
    missingRefRules.length === 0;

  const handlePublish = async () => {
    if (!canPublish || publishing) {
      return;
    }
    setPublishing(true);
    setActionError(null);
    const res = await publishChecklistVersion(checklistId, version);
    setPublishing(false);
    setPublishOpen(false);

    if (res.kind === "ok") {
      setData(res.payload);
      setActionNotice(
        `Checklist v${res.payload.version} published and locked as immutable.`,
      );
      return;
    }
    setActionError(res.message);
  };

  const handleClone = async () => {
    if (!cloneTargetVersion.trim() || cloning) {
      return;
    }
    setCloning(true);
    setActionError(null);
    const res = await cloneChecklistVersion(
      checklistId,
      version,
      cloneTargetVersion.trim(),
    );
    setCloning(false);
    setCloneOpen(false);

    if (res.kind === "ok") {
      router.push(
        `/admin/checklists/${encodeURIComponent(res.payload.checklist_id)}/versions/${encodeURIComponent(res.payload.version)}`,
      );
      return;
    }
    setActionError(res.message);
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
      title={data ? `${data.title} (v${data.version})` : `Checklist v${version}`}
      subtitle={
        data?.status === "published"
          ? `Published ${formatIstDateTime(data.published_at)}. Read-only snapshot; existing audits remain pinned to this version.`
          : "Draft checklist builder. Configure inspection rules, weights, N/A eligibility, and optional private reference images before publishing."
      }
      breadcrumbs={[
        { label: "Overview", href: "/admin" },
        { label: "Checklists", href: "/admin/checklists" },
        { label: `${checklistId} v${version}` },
      ]}
      actions={
        data ? (
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() =>
                setViewMode((m) => (m === "builder" ? "preview" : "builder"))
              }
              className="inline-flex min-h-[40px] items-center gap-2 rounded-md border border-slate-300 bg-white px-3.5 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
            >
              <Eye size={16} weight="bold" aria-hidden="true" />
              <span>
                {viewMode === "builder" ? "Dealer Preview" : "Back to Builder"}
              </span>
            </button>

            <button
              type="button"
              onClick={() => setCloneOpen(true)}
              className="inline-flex min-h-[40px] items-center gap-2 rounded-md border border-slate-300 bg-white px-3.5 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
            >
              <Copy size={16} weight="bold" aria-hidden="true" />
              <span>Clone to New Draft</span>
            </button>

            {isDraft && (
              <button
                type="button"
                disabled={!canPublish}
                onClick={() => setPublishOpen(true)}
                title={
                  !canPublish
                    ? "Add at least one rule and upload all required reference images to publish."
                    : undefined
                }
                className="inline-flex min-h-[40px] items-center gap-2 rounded-md bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-50"
              >
                <RocketLaunch size={16} weight="bold" aria-hidden="true" />
                <span>Publish Version</span>
              </button>
            )}
          </div>
        ) : undefined
      }
    >
      {loading && <WorkspaceSkeleton label="Loading checklist version" />}

      {!loading && error && (
        <ErrorAlert
          title="Unable to load checklist version"
          message={error}
          onRetry={() => void loadVersion()}
        />
      )}

      {!loading && !error && data && (
        <div className="space-y-6">
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-slate-200 bg-white px-5 py-3.5 shadow-xs">
            <div className="flex flex-wrap items-center gap-2">
              <ChecklistStatusBadge status={data.status} />
              <code className="font-mono text-xs text-slate-600">
                {data.checklist_id} · v{data.version}
              </code>
            </div>
            {data.status === "published" && (
              <p className="inline-flex items-center gap-1.5 text-xs font-medium text-slate-600">
                <Lock size={14} weight="bold" aria-hidden="true" />
                <span>Immutable — clone to a new draft to modify rules</span>
              </p>
            )}
          </div>

          {actionError && (
            <ErrorAlert
              title="Checklist action failed"
              message={actionError}
            />
          )}

          {actionNotice && (
            <p
              role="status"
              className="rounded-md border border-emerald-200 bg-emerald-50 px-4 py-2.5 text-sm text-emerald-950"
            >
              {actionNotice}
            </p>
          )}

          {isDraft && missingRefRules.length > 0 && (
            <div
              role="status"
              className="rounded-md border border-amber-200 bg-amber-50 px-4 py-3 text-xs text-amber-950"
            >
              Publish prerequisite: upload a reference image for{" "}
              {missingRefRules.map((r) => r.rule_id).join(", ")}.
            </div>
          )}

          {viewMode === "preview" ? (
            <section aria-label="Dealer checklist preview" className="space-y-4">
              <div className="rounded-lg border border-blue-200 bg-blue-50/50 px-4 py-3 text-sm text-blue-950">
                Previewing how rules and reference standards appear to dealers
                before submission.
              </div>
              {data.rules.length === 0 ? (
                <EmptyState
                  title="No rules to preview"
                  description="Add at least one rule in the builder to preview the dealer view."
                />
              ) : (
                <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
                  {data.rules.map((rule, idx) => (
                    <ChecklistRuleCard
                      key={rule.rule_id}
                      rule={rule}
                      index={idx}
                      previewBadge
                    />
                  ))}
                </div>
              )}
            </section>
          ) : (
            <>
              <section className="rounded-lg border border-slate-200 bg-white p-5 shadow-xs">
                <h2 className="mb-3 text-base font-semibold text-slate-900">
                  Version Metadata
                </h2>
                <form
                  onSubmit={(e) => void handleSaveMetadata(e)}
                  className="space-y-4"
                >
                  <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                    <FormField id="meta-title" label="Checklist title" required>
                      <input
                        id="meta-title"
                        type="text"
                        value={metaTitle}
                        onChange={(e) => setMetaTitle(e.target.value)}
                        disabled={!isDraft || savingMeta}
                        className={INPUT_BASE_CLASS}
                      />
                    </FormField>
                    <FormField id="meta-desc" label="Description">
                      <input
                        id="meta-desc"
                        type="text"
                        value={metaDesc}
                        onChange={(e) => setMetaDesc(e.target.value)}
                        disabled={!isDraft || savingMeta}
                        className={INPUT_BASE_CLASS}
                      />
                    </FormField>
                  </div>
                  {isDraft && (
                    <div className="flex justify-end">
                      <button
                        type="submit"
                        disabled={savingMeta}
                        className="inline-flex min-h-[38px] items-center gap-1.5 rounded-md border border-slate-300 bg-white px-3.5 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50"
                      >
                        <FloppyDisk size={15} weight="bold" aria-hidden="true" />
                        <span>{savingMeta ? "Saving..." : "Save Metadata"}</span>
                      </button>
                    </div>
                  )}
                </form>
              </section>

              <section className="space-y-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h2 className="text-base font-semibold text-slate-900">
                    Inspection Rules ({data.rules.length})
                  </h2>
                  {isDraft && (
                    <button
                      type="button"
                      onClick={openAddRule}
                      className="inline-flex min-h-[40px] items-center gap-1.5 rounded-md bg-blue-600 px-3.5 py-2 text-sm font-medium text-white hover:bg-blue-700"
                    >
                      <Plus size={16} weight="bold" aria-hidden="true" />
                      <span>Add Rule</span>
                    </button>
                  )}
                </div>

                {data.rules.length === 0 ? (
                  <EmptyState
                    title="No rules configured yet"
                    description="Add at least one compliance rule with observable criterion and required photographic view before publishing."
                    action={
                      isDraft ? (
                        <button
                          type="button"
                          onClick={openAddRule}
                          className="inline-flex min-h-[40px] items-center gap-1.5 rounded-md bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700"
                        >
                          <Plus size={16} weight="bold" aria-hidden="true" />
                          <span>Add First Rule</span>
                        </button>
                      ) : undefined
                    }
                  />
                ) : (
                  <div className="space-y-4">
                    {data.rules.map((rule, idx) => (
                      <article
                        key={rule.rule_id}
                        className="space-y-3 rounded-lg border border-slate-200 bg-white p-5 shadow-xs"
                      >
                        <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
                          <div className="min-w-0 space-y-1">
                            <div className="flex flex-wrap items-center gap-2">
                              <span className="font-mono text-xs font-semibold text-slate-500">
                                #{idx + 1}
                              </span>
                              <h3 className="text-base font-semibold text-slate-900">
                                {rule.title}
                              </h3>
                              <SeverityBadge severity={rule.severity} />
                              <StatusBadge
                                tone="neutral"
                                label={`Weight ${rule.weight}`}
                              />
                              {rule.na_eligible && (
                                <StatusBadge tone="info" label="N/A Eligible" />
                              )}
                              {rule.reference_image_required && (
                                <StatusBadge
                                  tone="warning"
                                  label="Ref Image Required"
                                />
                              )}
                              {rule.answer_type_status === "needs_human_confirmation" && (
                                <StatusBadge
                                  tone="danger"
                                  label="Answer Type Unresolved"
                                />
                              )}
                              {rule.verification_mode && (
                                <StatusBadge
                                  tone="info"
                                  label={rule.verification_mode}
                                />
                              )}
                              {rule.reference_image_required &&
                                rule.reference_image_id &&
                                rule.reference_approved_at && (
                                  <StatusBadge tone="success" label="Ref Approved" />
                                )}
                            </div>
                            <p className="font-mono text-xs text-slate-500">
                              {rule.rule_id}
                              {rule.source_question_id ? ` (source Q: ${rule.source_question_id})` : ""} · {rule.category}
                            </p>
                            {isDraft &&
                              rule.answer_type_status === "needs_human_confirmation" && (
                                <div className="mt-2 flex flex-wrap items-center gap-1.5 rounded border border-amber-200 bg-amber-50 px-2.5 py-2 text-xs text-amber-950">
                                  <span className="font-medium">Resolve answer type:</span>
                                  {(["visual_only", "mixed", "manual_only"] as const).map(
                                    (mode) => (
                                      <button
                                        key={mode}
                                        type="button"
                                        onClick={() =>
                                          void handleResolveAnswerType(rule.rule_id, mode)
                                        }
                                        className="rounded border border-amber-400 bg-white px-2 py-0.5 font-mono text-[11px] font-medium text-amber-950 hover:bg-amber-100"
                                      >
                                        Confirm {mode}
                                      </button>
                                    ),
                                  )}
                                </div>
                              )}
                            {isDraft &&
                              rule.reference_image_required &&
                              rule.reference_image_id &&
                              !rule.reference_approved_at && (
                                <div className="mt-2 flex flex-wrap items-center gap-2 rounded border border-amber-200 bg-amber-50 px-2.5 py-1.5 text-xs text-amber-950">
                                  <span>Reference uploaded — explicit admin approval required before publish.</span>
                                  <button
                                    type="button"
                                    onClick={() => void handleApproveReference(rule)}
                                    className="rounded bg-amber-700 px-2.5 py-1 font-medium text-white hover:bg-amber-800"
                                  >
                                    Approve Reference
                                  </button>
                                </div>
                              )}
                          </div>

                          {isDraft && (
                            <div className="flex flex-wrap items-center gap-1.5">
                              <button
                                type="button"
                                disabled={idx === 0}
                                onClick={() => void handleMoveRule(idx, -1)}
                                aria-label={`Move ${rule.title} up`}
                                className="inline-flex h-9 w-9 items-center justify-center rounded-md border border-slate-300 bg-white text-slate-700 hover:bg-slate-50 disabled:opacity-40"
                              >
                                <ArrowUp size={15} weight="bold" aria-hidden="true" />
                              </button>
                              <button
                                type="button"
                                disabled={idx === data.rules.length - 1}
                                onClick={() => void handleMoveRule(idx, 1)}
                                aria-label={`Move ${rule.title} down`}
                                className="inline-flex h-9 w-9 items-center justify-center rounded-md border border-slate-300 bg-white text-slate-700 hover:bg-slate-50 disabled:opacity-40"
                              >
                                <ArrowDown size={15} weight="bold" aria-hidden="true" />
                              </button>
                              <button
                                type="button"
                                onClick={() => openEditRule(rule)}
                                className="inline-flex min-h-[36px] items-center gap-1 rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
                              >
                                <PencilSimple size={14} weight="bold" aria-hidden="true" />
                                <span>Edit</span>
                              </button>
                              <button
                                type="button"
                                onClick={() => setDeleteRuleTarget(rule)}
                                className="inline-flex min-h-[36px] items-center gap-1 rounded-md border border-rose-300 bg-white px-2.5 py-1 text-xs font-medium text-rose-700 hover:bg-rose-50"
                              >
                                <Trash size={14} weight="bold" aria-hidden="true" />
                                <span>Remove</span>
                              </button>
                            </div>
                          )}
                        </div>

                        <div className="grid grid-cols-1 gap-3 text-sm lg:grid-cols-2">
                          <div className="rounded-md border border-slate-200 bg-slate-50 p-3">
                            <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                              Observable Criterion
                            </p>
                            <p className="mt-1 text-slate-800">{rule.criterion}</p>
                          </div>
                          <div className="rounded-md border border-slate-200 bg-slate-50 p-3">
                            <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                              Required View
                            </p>
                            <p className="mt-1 text-slate-800">
                              {rule.required_view}
                            </p>
                          </div>
                        </div>

                        <div className="space-y-2 border-t border-slate-100 pt-3">
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <span className="text-xs font-semibold text-slate-700">
                              Private Reference Image
                            </span>
                            {isDraft && (
                              <label className="inline-flex min-h-[36px] cursor-pointer items-center gap-1.5 rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50">
                                <UploadSimple
                                  size={14}
                                  weight="bold"
                                  aria-hidden="true"
                                />
                                <span>
                                  {uploadingRefRuleId === rule.rule_id
                                    ? "Uploading..."
                                    : rule.reference_image_id
                                      ? "Replace Reference Image"
                                      : "Upload Reference Image"}
                                </span>
                                <input
                                  type="file"
                                  accept="image/jpeg,image/png"
                                  disabled={uploadingRefRuleId === rule.rule_id}
                                  className="sr-only"
                                  onChange={(e) => {
                                    const file = e.target.files?.[0];
                                    e.target.value = "";
                                    void handleReferenceFile(rule.rule_id, file);
                                  }}
                                />
                              </label>
                            )}
                          </div>

                          {rule.reference_image_id ? (
                            <div className="space-y-2 max-w-lg">
                              <PrivateImage
                                kind="reference"
                                id={rule.reference_image_id}
                                privateUrl={rule.reference_image_url}
                                alt={`Reference standard for ${rule.title}`}
                                className="max-h-40 w-full rounded object-contain"
                              />
                              <PrivacyClearancePanel
                                mode="reference"
                                referenceImageId={rule.reference_image_id}
                                readOnly={!isDraft}
                              />
                            </div>
                          ) : (
                            <p className="text-xs text-slate-500">
                              {rule.reference_image_required
                                ? "Required before publishing — no reference image uploaded yet."
                                : "Optional reference image not attached."}
                            </p>
                          )}
                        </div>
                      </article>
                    ))}
                  </div>
                )}
              </section>
              <ChecklistVersionDiffPanel
                checklistId={checklistId}
                currentVersion={version}
              />
            </>
          )}
        </div>
      )}

      {/* Add / Edit Rule Dialog */}
      <ConfirmDialog
        open={ruleDialogOpen}
        title={editingRuleId ? `Edit rule ${editingRuleId}` : "Add inspection rule"}
        description="Define clear photographic requirements and observable pass/fail criteria."
        confirmLabel={editingRuleId ? "Save Rule" : "Add Rule"}
        busy={savingRule}
        onConfirm={() => void handleSaveRule()}
        onCancel={() => {
          if (!savingRule) {
            setRuleDialogOpen(false);
          }
        }}
      >
        <div className="max-h-[65dvh] space-y-3 overflow-y-auto pr-1">
          {ruleDialogError && (
            <ErrorAlert title="Rule validation failed" message={ruleDialogError} />
          )}
          <FormField
            id="rule-slug"
            label="Rule ID slug"
            required
            helper="Stable identifier (e.g. rule_promo_signage_visible)."
          >
            <input
              id="rule-slug"
              type="text"
              value={ruleIdInput}
              onChange={(e) => setRuleIdInput(e.target.value)}
              disabled={Boolean(editingRuleId) || savingRule}
              className={`${INPUT_BASE_CLASS} font-mono`}
            />
          </FormField>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <FormField id="rule-title" label="Rule title" required>
              <input
                id="rule-title"
                type="text"
                value={ruleTitle}
                onChange={(e) => setRuleTitle(e.target.value)}
                disabled={savingRule}
                className={INPUT_BASE_CLASS}
              />
            </FormField>
            <FormField id="rule-category" label="Category" required>
              <input
                id="rule-category"
                type="text"
                value={ruleCategory}
                onChange={(e) => setRuleCategory(e.target.value)}
                disabled={savingRule}
                className={INPUT_BASE_CLASS}
              />
            </FormField>
          </div>
          <FormField id="rule-criterion" label="Visible criterion" required>
            <textarea
              id="rule-criterion"
              rows={2}
              value={ruleCriterion}
              onChange={(e) => setRuleCriterion(e.target.value)}
              disabled={savingRule}
              className={INPUT_BASE_CLASS}
            />
          </FormField>
          <FormField id="rule-view" label="Required photographic view" required>
            <input
              id="rule-view"
              type="text"
              value={ruleView}
              onChange={(e) => setRuleView(e.target.value)}
              disabled={savingRule}
              className={INPUT_BASE_CLASS}
            />
          </FormField>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <FormField id="rule-weight" label="Weight (metadata)" required>
              <input
                id="rule-weight"
                type="number"
                min={1}
                step={1}
                value={ruleWeight}
                onChange={(e) => setRuleWeight(e.target.value)}
                disabled={savingRule}
                className={INPUT_BASE_CLASS}
              />
            </FormField>
            <FormField id="rule-severity" label="Severity" required>
              <select
                id="rule-severity"
                value={ruleSeverity}
                onChange={(e) => setRuleSeverity(e.target.value as RuleSeverity)}
                disabled={savingRule}
                className={INPUT_BASE_CLASS}
              >
                {RULE_SEVERITIES.map((sev) => (
                  <option key={sev} value={sev}>
                    {sev}
                  </option>
                ))}
              </select>
            </FormField>
          </div>

          <div className="space-y-2 pt-1 text-sm">
            <label className="flex items-center gap-2 text-slate-800">
              <input
                type="checkbox"
                checked={ruleNaEligible}
                onChange={(e) => setRuleNaEligible(e.target.checked)}
                disabled={savingRule}
                className="h-4 w-4 rounded border-slate-300 text-blue-600"
              />
              <span>Allow dealer to request Not Applicable (N/A)</span>
            </label>
            <label className="flex items-center gap-2 text-slate-800">
              <input
                type="checkbox"
                checked={ruleRefRequired}
                onChange={(e) => setRuleRefRequired(e.target.checked)}
                disabled={savingRule}
                className="h-4 w-4 rounded border-slate-300 text-blue-600"
              />
              <span>Require private reference image before publishing</span>
            </label>
          </div>
        </div>
      </ConfirmDialog>

      <ConfirmDialog
        open={publishOpen}
        title="Publish immutable checklist version?"
        description={`Publishing ${checklistId} v${version} permanently locks its rules and reference images. Future edits will require cloning to a new draft version, and assigned audits will always keep this frozen snapshot.`}
        confirmLabel="Publish & Lock Version"
        busy={publishing}
        onConfirm={() => void handlePublish()}
        onCancel={() => {
          if (!publishing) {
            setPublishOpen(false);
          }
        }}
      />

      <ConfirmDialog
        open={cloneOpen}
        title="Clone to new draft version"
        description={`Create a new editable draft copied from ${checklistId} v${version}. Existing published versions and assigned audits remain untouched.`}
        confirmLabel="Clone Draft"
        busy={cloning}
        onConfirm={() => void handleClone()}
        onCancel={() => {
          if (!cloning) {
            setCloneOpen(false);
          }
        }}
      >
        <FormField id="clone-ver" label="New version number" required>
          <input
            id="clone-ver"
            type="text"
            value={cloneTargetVersion}
            onChange={(e) => setCloneTargetVersion(e.target.value)}
            placeholder="1.1.0 or 2.0.0"
            disabled={cloning}
            className={`${INPUT_BASE_CLASS} font-mono`}
          />
        </FormField>
      </ConfirmDialog>

      <ConfirmDialog
        open={deleteRuleTarget !== null}
        title="Remove rule from draft?"
        description={`Remove ${deleteRuleTarget?.rule_id ?? ""} from this draft checklist version?`}
        confirmLabel="Remove Rule"
        tone="danger"
        busy={deletingRule}
        onConfirm={() => void handleDeleteRule()}
        onCancel={() => {
          if (!deletingRule) {
            setDeleteRuleTarget(null);
          }
        }}
      />
    </AppShell>
  );
}
