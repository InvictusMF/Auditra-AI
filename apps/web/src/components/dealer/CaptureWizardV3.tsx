"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import {
  Camera,
  CheckCircle,
  LinkSimple,
  PaperPlaneTilt,
  ShieldCheck,
  Trash,
  UploadSimple,
  Warning,
} from "@phosphor-icons/react";
import {
  getDealerDraft,
  saveDealerDraft,
} from "@/lib/api";
import {
  createIdempotencyKey,
  createUploadBatch,
  createUploadIntent,
  finalizeUploadIntent,
  getAuditCapturePlan,
  getUploadBatch,
  linkEvidenceViews,
  recordAuditConsent,
  submitAuditV3,
  unlinkDraftEvidence,
  uploadToSignedPutUrl,
} from "@/lib/api-b3";
import { sha256HexFromBlob } from "@/lib/audit-b3-helpers";
import type {
  AuditDetailDto,
  DraftNaRequestDto,
  UploadedEvidenceB2Dto,
} from "@/lib/contracts-b2";
import type {
  CapturePlanDto,
  UploadBatchDto,
} from "@/lib/contracts-b3";
import { formatIstDateTime, isAuditOverdue } from "@/lib/datetime";
import {
  formatByteSize,
  validateEvidenceFile,
} from "@/lib/evidence-validation";
import { AuditHistoryPanel } from "@/components/shared/AuditHistoryPanel";
import { AuditReportsPanel } from "@/components/shared/AuditReportsPanel";
import { PrivateImage } from "@/components/shared/PrivateImage";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { ErrorAlert } from "@/components/ui/ErrorAlert";
import {
  AuditStatusBadge,
  OverdueBadge,
  SeverityBadge,
  StatusBadge,
  VerificationModeBadge,
} from "@/components/ui/StatusBadge";

interface UploadActivity {
  ruleId: string;
  slotId: string | null;
  phase: "hashing" | "intent" | "transferring" | "finalizing" | "error";
  progressPct: number | null;
  message: string;
}

export function CaptureWizardV3({
  audit,
  onAuditUpdated,
}: {
  audit: AuditDetailDto;
  onAuditUpdated: () => Promise<void>;
}) {
  const [capturePlan, setCapturePlan] = useState<CapturePlanDto | null>(null);
  const [auditRevision, setAuditRevision] = useState<number>(audit.revision ?? 1);
  const [ruleEvidenceMap, setRuleEvidenceMap] = useState<Record<string, string[]>>({});
  const [evidenceMeta, setEvidenceMeta] = useState<Record<string, UploadedEvidenceB2Dto>>({});
  const [naRequests, setNaRequests] = useState<DraftNaRequestDto[]>([]);
  const [activeBatch, setActiveBatch] = useState<UploadBatchDto | null>(null);
  const [batchHistory, setBatchHistory] = useState<UploadBatchDto[]>([]);

  const [activeGroup, setActiveGroup] = useState<string>("ALL");
  const [activeRuleId, setActiveRuleId] = useState<string | null>(null);
  const [localPreviews, setLocalPreviews] = useState<Record<string, string>>({});
  const previewUrlsRef = useRef<Set<string>>(new Set());

  const [uploadActivity, setUploadActivity] = useState<UploadActivity | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [consentBusy, setConsentBusy] = useState(false);
  const [submitOpen, setSubmitOpen] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [submitIdemKey, setSubmitIdemKey] = useState(() => createIdempotencyKey("subv3"));
  const [historyRefreshKey, setHistoryRefreshKey] = useState(0);

  const isEditable =
    audit.status === "assigned" ||
    audit.status === "in_progress" ||
    audit.status === "retake_requested";

  const isReadOnlyPostBaseline =
    audit.status === "correction_open" ||
    audit.status === "closed" ||
    audit.status === "superseded" ||
    audit.status === "review_completed";

  const revokeAllPreviews = useCallback(() => {
    for (const url of previewUrlsRef.current) {
      URL.revokeObjectURL(url);
    }
    previewUrlsRef.current.clear();
  }, []);

  useEffect(() => {
    return () => revokeAllPreviews();
  }, [revokeAllPreviews]);

  const loadWizardState = useCallback(
    async (signal?: AbortSignal) => {
      const [planRes, draftRes] = await Promise.all([
        getAuditCapturePlan(audit.audit_id, { signal }),
        getDealerDraft(audit.audit_id, { signal }),
      ]);
      if (signal?.aborted) {
        return;
      }
      if (planRes.kind === "ok") {
        setCapturePlan(planRes.payload);
        setAuditRevision(planRes.revision ?? planRes.payload.revision);
        setActiveRuleId((prev) => prev ?? planRes.payload.rules[0]?.rule_id ?? null);
      } else if (!(planRes.kind === "network_error" && planRes.aborted)) {
        setError(planRes.message);
      }
      if (draftRes.kind === "ok") {
        setRuleEvidenceMap(draftRes.payload.rule_evidence_map);
        setNaRequests(draftRes.payload.na_requests);
        const meta: Record<string, UploadedEvidenceB2Dto> = {};
        for (const item of draftRes.payload.evidence_items) {
          meta[item.evidence_id] = item;
        }
        setEvidenceMeta(meta);
      }
    },
    [audit.audit_id],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadWizardState(controller.signal);
    return () => controller.abort();
  }, [loadWizardState]);

  const ruleDetailMap = useMemo(() => {
    const map = new Map<string, AuditDetailDto["rules"][number]>();
    for (const r of audit.rules) {
      map.set(r.rule_id, r);
    }
    return map;
  }, [audit.rules]);

  const groups = useMemo(() => {
    const names: string[] = [];
    const seen = new Set<string>();
    for (const r of capturePlan?.rules ?? []) {
      const g = r.focus_area_title ?? ruleDetailMap.get(r.rule_id)?.category ?? "General";
      if (!seen.has(g)) {
        seen.add(g);
        names.push(g);
      }
    }
    return names;
  }, [capturePlan, ruleDetailMap]);

  const openRetakeRuleIds = useMemo(() => {
    return new Set(
      audit.retakes.filter((rt) => rt.status === "open").map((rt) => rt.rule_id),
    );
  }, [audit.retakes]);

  const visibleRules = useMemo(() => {
    const all = capturePlan?.rules ?? [];
    if (activeGroup === "ALL") {
      return all;
    }
    return all.filter(
      (r) => (r.focus_area_title ?? ruleDetailMap.get(r.rule_id)?.category ?? "General") === activeGroup,
    );
  }, [activeGroup, capturePlan, ruleDetailMap]);

  const currentRule = useMemo(() => {
    if (!capturePlan) {
      return null;
    }
    return (
      capturePlan.rules.find((r) => r.rule_id === activeRuleId) ??
      capturePlan.rules[0] ??
      null
    );
  }, [activeRuleId, capturePlan]);

  const progressStats = useMemo(() => {
    const rules = capturePlan?.rules ?? [];
    let readyCount = 0;
    const blockers: string[] = [];
    const requiredRules =
      audit.status === "retake_requested" && openRetakeRuleIds.size > 0
        ? rules.filter((r) => openRetakeRuleIds.has(r.rule_id))
        : rules;

    for (const r of requiredRules) {
      const evs = ruleEvidenceMap[r.rule_id] ?? [];
      const na = naRequests.find((n) => n.rule_id === r.rule_id);
      const isNaEligible = ruleDetailMap.get(r.rule_id)?.na_eligible ?? false;
      const validNa = Boolean(na && na.reason.trim() && isNaEligible && na.status !== "rejected");
      if (validNa) {
        readyCount += 1;
        continue;
      }
      const missingSlots = r.view_slots.filter((sl) => {
        if (sl.required_count < 1) {
          return false;
        }
        const distinctCount = new Set(sl.linked_evidence_ids).size;
        return distinctCount < sl.required_count;
      });
      if (evs.length > 0 && missingSlots.length === 0) {
        readyCount += 1;
      } else if (evs.length === 0) {
        blockers.push(`${r.source_question_id ?? r.rule_id}: missing photograph or eligible N/A`);
      } else {
        blockers.push(
          `${r.source_question_id ?? r.rule_id}: ${missingSlots.length} required view slot(s) unlinked`,
        );
      }
    }
    return { readyCount, totalCount: requiredRules.length, blockers };
  }, [audit.status, capturePlan, naRequests, openRetakeRuleIds, ruleDetailMap, ruleEvidenceMap]);

  const handleConsentDecision = async (decision: "granted" | "withdrawn") => {
    if (consentBusy) {
      return;
    }
    setConsentBusy(true);
    setError(null);
    setNotice(null);
    const res = await recordAuditConsent({
      auditId: audit.audit_id,
      decision,
      ifMatchRevision: auditRevision,
      idempotencyKey: createIdempotencyKey("cns"),
    });
    setConsentBusy(false);
    if (res.kind === "ok") {
      setAuditRevision(res.revision ?? res.payload.audit_revision);
      setCapturePlan((prev) =>
        prev ? { ...prev, consent_status: decision, revision: res.payload.audit_revision } : prev,
      );
      setNotice(
        decision === "granted"
          ? "External processing consent recorded. Eligible photos may receive advisory AI review."
          : "External processing consent withdrawn or declined. This audit continues with manual auditor review.",
      );
      setHistoryRefreshKey((k) => k + 1);
      return;
    }
    setError(res.message);
    if (res.kind === "http_error" && res.category === "stale_revision") {
      await loadWizardState();
    }
  };

  const ensureOpenBatchWithCapacity = async (): Promise<UploadBatchDto | null> => {
    if (activeBatch) {
      const refreshed = await getUploadBatch(audit.audit_id, activeBatch.batch_id);
      if (refreshed.kind === "ok") {
        setActiveBatch(refreshed.payload);
        if (
          refreshed.payload.status === "open" &&
          refreshed.payload.committed_count < refreshed.payload.max_images &&
          refreshed.payload.intent_ids.length < refreshed.payload.max_images
        ) {
          return refreshed.payload;
        }
      }
    }
    const created = await createUploadBatch(audit.audit_id, "submission");
    if (created.kind !== "ok") {
      setError(created.message);
      return null;
    }
    setActiveBatch(created.payload);
    setBatchHistory((prev) => [...prev, created.payload]);
    setNotice(
      activeBatch
        ? `Started new upload batch ${created.payload.batch_id} (previous batch reached the 20-image cap).`
        : `Created upload batch ${created.payload.batch_id} (0/${created.payload.max_images}).`,
    );
    return created.payload;
  };

  const handleUploadFile = async (params: {
    ruleId: string;
    slotId: string | null;
    file: File | null;
  }) => {
    if (!params.file || !isEditable || uploadActivity) {
      return;
    }
    const check = validateEvidenceFile(params.file);
    if (!check.valid) {
      setError(check.error);
      return;
    }

    setError(null);
    setNotice(null);

    const previewUrl = URL.createObjectURL(params.file);
    previewUrlsRef.current.add(previewUrl);
    setLocalPreviews((prev) => {
      const old = prev[params.ruleId];
      if (old) {
        URL.revokeObjectURL(old);
        previewUrlsRef.current.delete(old);
      }
      return { ...prev, [params.ruleId]: previewUrl };
    });

    try {
      setUploadActivity({
        ruleId: params.ruleId,
        slotId: params.slotId,
        phase: "hashing",
        progressPct: null,
        message: `Computing SHA-256 for ${params.file.name}...`,
      });
      const sha256Hex = await sha256HexFromBlob(params.file);

      const batch = await ensureOpenBatchWithCapacity();
      if (!batch) {
        setUploadActivity(null);
        return;
      }

      setUploadActivity({
        ruleId: params.ruleId,
        slotId: params.slotId,
        phase: "intent",
        progressPct: null,
        message: "Reserving upload intent inside current batch...",
      });
      const preferredMode = capturePlan?.upload_mode ?? "local_multipart";
      const intentRes = await createUploadIntent({
        auditId: audit.audit_id,
        batchId: batch.batch_id,
        batchRevision: batch.revision,
        ruleId: params.ruleId,
        viewSlotId: params.slotId,
        uploadMode: preferredMode,
        declaredMediaType: check.mediaType,
        declaredByteSize: params.file.size,
        declaredSha256Hex: sha256Hex,
        idempotencyKey: createIdempotencyKey("int"),
      });

      if (intentRes.kind !== "ok") {
        setUploadActivity({
          ruleId: params.ruleId,
          slotId: params.slotId,
          phase: "error",
          progressPct: null,
          message: intentRes.message,
        });
        setError(intentRes.message);
        return;
      }

      const intent = intentRes.payload;
      let fileForFinalize: File | undefined = params.file;
      if (intent.upload_mode === "direct_put" && intent.upload_url) {
        setUploadActivity({
          ruleId: params.ruleId,
          slotId: params.slotId,
          phase: "transferring",
          progressPct: null,
          message: "Uploading directly to private object storage...",
        });
        const putRes = await uploadToSignedPutUrl({
          uploadUrl: intent.upload_url,
          requiredHeaders: intent.required_headers,
          file: params.file,
        });
        if (!putRes.ok) {
          setUploadActivity(null);
          setError(putRes.message);
          return;
        }
        fileForFinalize = undefined;
      }

      setUploadActivity({
        ruleId: params.ruleId,
        slotId: params.slotId,
        phase: "finalizing",
        progressPct: null,
        message: "Validating image and committing server receipt...",
      });
      const finRes = await finalizeUploadIntent({
        auditId: audit.audit_id,
        intentId: intent.intent_id,
        file: fileForFinalize,
        ifMatchBatchRevision: intent.batch_revision,
        idempotencyKey: createIdempotencyKey("fin"),
      });
      setUploadActivity(null);

      if (finRes.kind !== "ok") {
        setError(finRes.message);
        return;
      }

      const uploaded = finRes.payload;
      setEvidenceMeta((prev) => ({ ...prev, [uploaded.evidence_id]: uploaded }));
      setRuleEvidenceMap((prev) => {
        const list = prev[params.ruleId] ?? [];
        if (list.includes(uploaded.evidence_id)) {
          return prev;
        }
        return { ...prev, [params.ruleId]: [...list, uploaded.evidence_id] };
      });

      const refreshedBatch = await getUploadBatch(audit.audit_id, batch.batch_id);
      if (refreshedBatch.kind === "ok") {
        setActiveBatch(refreshedBatch.payload);
        setBatchHistory((prev) =>
          prev.map((b) =>
            b.batch_id === refreshedBatch.payload.batch_id
              ? refreshedBatch.payload
              : b,
          ),
        );
      }

      await loadWizardState();
      setNotice(
        uploaded.quality_warnings.length > 0
          ? `Uploaded ${uploaded.evidence_id}. Review the image quality notes below (non-blocking).`
          : `Uploaded ${uploaded.evidence_id} and received server receipt.`,
      );
    } catch {
      setUploadActivity(null);
      setError("Upload failed unexpectedly. Refresh the capture plan before retrying.");
    }
  };

  const handleLinkSharedView = async (ruleId: string, evidenceId: string, slotId: string) => {
    setError(null);
    const res = await linkEvidenceViews({
      auditId: audit.audit_id,
      evidenceId,
      ruleId,
      viewSlotIds: [slotId],
    });
    if (res.kind === "ok") {
      setNotice(`Linked ${evidenceId} to slot ${slotId}.`);
      await loadWizardState();
      return;
    }
    setError(res.message);
  };

  const handleUnlinkEvidence = async (evidenceId: string) => {
    setError(null);
    const res = await unlinkDraftEvidence(audit.audit_id, evidenceId);
    if (res.kind === "ok") {
      setNotice(`Removed draft link for ${evidenceId}.`);
      await loadWizardState();
      return;
    }
    setError(res.message);
  };

  const handleNaReasonSave = async (ruleId: string, reason: string) => {
    const nextNa = naRequests.filter((n) => n.rule_id !== ruleId);
    if (reason.trim()) {
      nextNa.push({ rule_id: ruleId, reason: reason.trim() });
    }
    setNaRequests(nextNa);
    const res = await saveDealerDraft(audit.audit_id, {
      rule_evidence_map: ruleEvidenceMap,
      na_requests: nextNa.map((n) => ({ rule_id: n.rule_id, reason: n.reason })),
    });
    if (res.kind === "ok") {
      setNotice(`Saved N/A request draft for ${ruleId}.`);
    } else {
      setError(res.message);
    }
  };

  const handleFinalSubmit = async () => {
    if (submitting) {
      return;
    }
    setSubmitting(true);
    setError(null);
    const subType = audit.status === "retake_requested" ? "retake" : "initial";
    const res = await submitAuditV3({
      auditId: audit.audit_id,
      submissionType: subType,
      ifMatchRevision: auditRevision,
      idempotencyKey: submitIdemKey,
    });
    setSubmitting(false);
    if (res.kind === "ok") {
      setSubmitOpen(false);
      setNotice(
        `Submitted package v${res.payload.submission_version} (${res.payload.submission_id}). ${res.payload.analysis_job_ids.length} analysis job(s) queued.`,
      );
      setHistoryRefreshKey((k) => k + 1);
      await onAuditUpdated();
      await loadWizardState();
      return;
    }
    setError(res.message);
    if (res.kind === "http_error" && res.category === "stale_revision") {
      await loadWizardState();
    }
  };

  const consentStatus = capturePlan?.consent_status ?? "absent";
  const currentRuleDetail = currentRule ? ruleDetailMap.get(currentRule.rule_id) : undefined;
  const currentRuleEvIds = currentRule ? ruleEvidenceMap[currentRule.rule_id] ?? [] : [];
  const currentNa = currentRule ? naRequests.find((n) => n.rule_id === currentRule.rule_id) : undefined;

  return (
    <div className="space-y-5">
      {/* Header status strip */}
      <section className="flex flex-col gap-3 rounded-lg border border-slate-200 bg-white p-4 shadow-xs sm:flex-row sm:items-center sm:justify-between">
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <AuditStatusBadge status={audit.status} />
            {isAuditOverdue(audit) && <OverdueBadge />}
            <StatusBadge tone="info" label={`v3 · rev ${auditRevision}`} />
          </div>
          <p className="text-sm font-medium text-slate-900">
            {audit.outlet_name} · {audit.checklist_title ?? audit.checklist_id} v{audit.checklist_version}
          </p>
          <p className="font-mono text-xs tabular-nums text-slate-600">
            Deadline: {formatIstDateTime(audit.active_retake_due_at ?? audit.due_at)}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {isReadOnlyPostBaseline && (
            <Link
              href={`/tasks?audit_id=${encodeURIComponent(audit.audit_id)}`}
              className="inline-flex min-h-[40px] items-center rounded-md bg-blue-600 px-3.5 py-2 text-xs font-medium text-white hover:bg-blue-700"
            >
              Open Corrective Tasks
            </Link>
          )}
          <div className="rounded-md border border-slate-200 bg-slate-50 px-3 py-2 text-right">
            <p className="text-[11px] font-medium text-slate-600">Wizard Progress</p>
            <p className="font-mono text-sm font-semibold tabular-nums text-slate-900">
              {progressStats.readyCount}/{progressStats.totalCount} ready
            </p>
          </div>
        </div>
      </section>

      {error && <ErrorAlert message={error} />}
      {notice && (
        <p role="status" className="rounded-md border border-blue-200 bg-blue-50 px-4 py-2.5 text-sm text-blue-900">
          {notice}
        </p>
      )}

      {/* Privacy Consent Disclosure */}
      <section
        aria-label="External AI processing privacy consent"
        className="flex flex-col gap-3 rounded-lg border border-slate-200 bg-white p-4 sm:flex-row sm:items-center sm:justify-between"
      >
        <div className="flex items-start gap-2.5">
          <ShieldCheck
            size={20}
            weight="bold"
            className={
              consentStatus === "granted" ? "mt-0.5 text-emerald-700" : "mt-0.5 text-slate-600"
            }
            aria-hidden="true"
          />
          <div className="space-y-0.5">
            <h2 className="text-sm font-semibold text-slate-900">
              External Processing Preference:{" "}
              <span className="capitalize">{consentStatus}</span>
            </h2>
            <p className="max-w-[68ch] text-xs text-slate-600">
              Optional automated photo screening requires explicit consent. Declining or withdrawing consent never blocks your submission — your audit proceeds with manual human auditor review.
            </p>
          </div>
        </div>
        {isEditable && (
          <div className="flex flex-wrap items-center gap-2">
            {consentStatus !== "granted" ? (
              <button
                type="button"
                disabled={consentBusy}
                onClick={() => void handleConsentDecision("granted")}
                className="inline-flex min-h-[38px] items-center rounded-md border border-emerald-300 bg-emerald-50 px-3 py-1.5 text-xs font-medium text-emerald-900 hover:bg-emerald-100 disabled:opacity-50"
              >
                {consentBusy ? "Saving..." : "Grant Consent"}
              </button>
            ) : (
              <button
                type="button"
                disabled={consentBusy}
                onClick={() => void handleConsentDecision("withdrawn")}
                className="inline-flex min-h-[38px] items-center rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-800 hover:bg-slate-50 disabled:opacity-50"
              >
                {consentBusy ? "Saving..." : "Withdraw (Manual Only)"}
              </button>
            )}
          </div>
        )}
      </section>

      {/* Active Batch Counter */}
      {isEditable && (
        <section className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 bg-slate-50 px-4 py-2.5 text-xs text-slate-700">
          <div>
            {activeBatch ? (
              <span>
                Active batch <span className="font-mono font-semibold text-slate-900">{activeBatch.batch_id}</span>:{" "}
                <span className="font-mono tabular-nums font-semibold">
                  {activeBatch.committed_count}/{activeBatch.max_images}
                </span>{" "}
                photos (rev {activeBatch.revision}) · Photo 21 automatically starts a new batch.
              </span>
            ) : (
              <span>
                Bounded multi-batch uploads: up to 20 unique JPEG/PNG images (10 MiB max) per batch across all questions.
              </span>
            )}
          </div>
          {batchHistory.length > 1 && (
            <span className="font-mono text-[11px] text-slate-600">
              {batchHistory.length} batches in session
            </span>
          )}
        </section>
      )}

      {/* Retake banner */}
      {audit.status === "retake_requested" && openRetakeRuleIds.size > 0 && (
        <section className="rounded-lg border border-amber-300 bg-amber-50 p-4 text-xs text-amber-950">
          <h2 className="flex items-center gap-1.5 text-sm font-semibold">
            <Warning size={16} weight="bold" aria-hidden="true" />
            <span>Targeted Retake Requested ({openRetakeRuleIds.size} rule(s))</span>
          </h2>
          <ul className="mt-2 space-y-1">
            {audit.retakes
              .filter((r) => r.status === "open")
              .map((rt) => (
                <li key={rt.retake_id}>
                  <span className="font-mono font-semibold">{rt.rule_id}</span>: {rt.reason} (due {formatIstDateTime(rt.retake_due_at)})
                </li>
              ))}
          </ul>
        </section>
      )}

      {/* Main Split Guided Wizard */}
      {capturePlan && (
        <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
          {/* Question navigation */}
          <aside className="space-y-3 lg:col-span-4">
            <div className="rounded-lg border border-slate-200 bg-white p-3">
              <label htmlFor="wizard-group-filter" className="block text-xs font-medium text-slate-700">
                Section / Focus Area
              </label>
              <select
                id="wizard-group-filter"
                value={activeGroup}
                onChange={(e) => setActiveGroup(e.target.value)}
                className="mt-1.5 min-h-[38px] w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-900"
              >
                <option value="ALL">All Questions ({capturePlan.rules.length})</option>
                {groups.map((g) => (
                  <option key={g} value={g}>
                    {g}
                  </option>
                ))}
              </select>
            </div>

            <div className="max-h-[480px] overflow-y-auto rounded-lg border border-slate-200 bg-white">
              <ul className="divide-y divide-slate-200">
                {visibleRules.map((r) => {
                  const evs = ruleEvidenceMap[r.rule_id] ?? [];
                  const na = naRequests.find((n) => n.rule_id === r.rule_id);
                  const isReady = evs.length > 0 || Boolean(na?.reason?.trim());
                  const isActive = currentRule?.rule_id === r.rule_id;
                  const isRetakeTarget = openRetakeRuleIds.has(r.rule_id);
                  return (
                    <li key={r.rule_id}>
                      <button
                        type="button"
                        onClick={() => setActiveRuleId(r.rule_id)}
                        className={`flex w-full items-start justify-between gap-2 px-3 py-2.5 text-left text-xs transition-colors ${
                          isActive
                            ? "bg-blue-50 text-blue-950"
                            : "text-slate-800 hover:bg-slate-50"
                        }`}
                      >
                        <div className="min-w-0">
                          <p className="font-mono font-semibold">
                            {r.source_question_id ?? r.rule_id}
                            {isRetakeTarget && (
                              <span className="ml-1.5 rounded bg-amber-100 px-1 text-[10px] text-amber-900">
                                RETAKE
                              </span>
                            )}
                          </p>
                          <p className="mt-0.5 truncate text-slate-700">{r.title}</p>
                        </div>
                        <span className="shrink-0">
                          {isReady ? (
                            <CheckCircle size={16} weight="fill" className="text-emerald-600" aria-label="Ready" />
                          ) : (
                            <span
                              className={`font-mono text-[10px] ${
                                isActive ? "text-blue-900" : "text-slate-600"
                              }`}
                            >
                              Pending
                            </span>
                          )}
                        </span>
                      </button>
                    </li>
                  );
                })}
              </ul>
            </div>
          </aside>

          {/* Active question card */}
          <section className="space-y-4 lg:col-span-8">
            {currentRule && (
              <article className="space-y-4 rounded-lg border border-slate-200 bg-white p-5 shadow-xs">
                <div className="flex flex-wrap items-start justify-between gap-2 border-b border-slate-100 pb-3">
                  <div className="space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-mono text-xs font-semibold text-slate-600">
                        {currentRule.source_question_id ?? currentRule.rule_id}
                      </span>
                      <VerificationModeBadge mode={currentRule.verification_mode} />
                      <SeverityBadge
                        severity={
                          currentRule.severity === "critical" || currentRule.severity === "minor"
                            ? currentRule.severity
                            : "major"
                        }
                      />
                      <span className="font-mono text-xs tabular-nums text-slate-500">
                        wt {currentRule.weight}
                      </span>
                    </div>
                    <h2 className="text-lg font-semibold text-slate-900">
                      {currentRule.title}
                    </h2>
                    <p className="text-sm text-slate-700">{currentRule.criterion}</p>
                  </div>
                </div>

                <div className="rounded-md border border-slate-200 bg-slate-50 p-3 text-xs text-slate-800">
                  <p className="font-semibold text-slate-900">What to photograph</p>
                  <p className="mt-1">{currentRule.required_view}</p>
                  {currentRule.verification_mode === "manual_only" && (
                    <p className="mt-1.5 text-slate-600">
                      This question requires manual human verification. Automated visual analysis is skipped.
                    </p>
                  )}
                </div>

                {currentRuleDetail?.reference_image_id && (
                  <div className="space-y-1.5">
                    <p className="text-xs font-semibold text-slate-700">
                      Approved Reference Standard
                    </p>
                    <PrivateImage
                      kind="reference"
                      id={currentRuleDetail.reference_image_id}
                      privateUrl={currentRuleDetail.reference_image_url}
                      alt={`Approved reference for ${currentRule.title}`}
                      className="max-h-48 w-full rounded-md border border-slate-200 object-contain"
                    />
                  </div>
                )}

                {/* Upload Controls */}
                {isEditable && (
                  <div className="space-y-3">
                    {uploadActivity?.ruleId === currentRule.rule_id && (
                      <div role="status" aria-live="polite" className="space-y-1.5 rounded-md border border-blue-200 bg-blue-50 p-3 text-xs text-blue-900">
                        <p className="font-medium">{uploadActivity.message}</p>
                        <div className="h-1.5 w-full overflow-hidden rounded-full bg-blue-100" aria-hidden="true">
                          {uploadActivity.progressPct !== null ? (
                            <div
                              className="h-full bg-blue-600 transition-transform"
                              style={{ width: `${Math.max(0, Math.min(100, uploadActivity.progressPct))}%` }}
                            />
                          ) : (
                            <div className="h-full w-1/2 animate-pulse rounded-full bg-blue-500" />
                          )}
                        </div>
                      </div>
                    )}

                    <div className="flex flex-wrap items-center gap-2">
                      <label className="inline-flex min-h-[44px] cursor-pointer items-center gap-2 rounded-md bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700">
                        <Camera size={18} weight="bold" aria-hidden="true" />
                        <span>Take Photo</span>
                        <input
                          type="file"
                          accept="image/jpeg,image/png"
                          capture="environment"
                          className="sr-only"
                          disabled={Boolean(uploadActivity)}
                          onChange={(e) => {
                            const file = e.target.files?.[0] ?? null;
                            e.target.value = "";
                            void handleUploadFile({
                              ruleId: currentRule.rule_id,
                              slotId: currentRule.view_slots[0]?.view_slot_id ?? null,
                              file,
                            });
                          }}
                        />
                      </label>
                      <label className="inline-flex min-h-[44px] cursor-pointer items-center gap-2 rounded-md border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-800 hover:bg-slate-50">
                        <UploadSimple size={18} weight="bold" aria-hidden="true" />
                        <span>Choose JPEG / PNG</span>
                        <input
                          type="file"
                          accept="image/jpeg,image/png"
                          className="sr-only"
                          disabled={Boolean(uploadActivity)}
                          onChange={(e) => {
                            const file = e.target.files?.[0] ?? null;
                            e.target.value = "";
                            void handleUploadFile({
                              ruleId: currentRule.rule_id,
                              slotId: currentRule.view_slots[0]?.view_slot_id ?? null,
                              file,
                            });
                          }}
                        />
                      </label>
                    </div>
                  </div>
                )}

                {/* Local preview (clearly marked temporary, not proof of receipt) */}
                {localPreviews[currentRule.rule_id] && currentRuleEvIds.length === 0 && (
                  <p className="text-xs text-slate-600">
                    Local preview selected — waiting for server receipt to confirm upload.
                  </p>
                )}

                {/* Required View Slots */}
                {currentRule.view_slots.length > 0 && (
                  <div className="space-y-2 border-t border-slate-100 pt-3">
                    <h3 className="text-xs font-semibold text-slate-800">
                      Required Views ({currentRule.view_slots.length})
                    </h3>
                    <ul className="space-y-2">
                      {currentRule.view_slots.map((sl) => (
                        <li
                          key={sl.view_slot_id}
                          className="flex flex-col gap-2 rounded-md border border-slate-200 bg-slate-50 px-3 py-2 text-xs sm:flex-row sm:items-center sm:justify-between"
                        >
                          <div>
                            <p className="font-medium text-slate-900">{sl.slot_label}</p>
                            <p className="font-mono text-[11px] text-slate-600">
                              {sl.linked_evidence_ids.length > 0
                                ? `Linked: ${sl.linked_evidence_ids.join(", ")}`
                                : "No photo linked yet"}
                            </p>
                          </div>
                          {isEditable && currentRuleEvIds.length > 0 && sl.linked_evidence_ids.length === 0 && (
                            <button
                              type="button"
                              onClick={() =>
                                void handleLinkSharedView(
                                  currentRule.rule_id,
                                  currentRuleEvIds[currentRuleEvIds.length - 1],
                                  sl.view_slot_id,
                                )
                              }
                              className="inline-flex min-h-[32px] items-center gap-1 rounded-md border border-slate-300 bg-white px-2.5 py-1 font-medium text-slate-800 hover:bg-slate-100"
                            >
                              <LinkSimple size={13} weight="bold" aria-hidden="true" />
                              <span>Link latest photo</span>
                            </button>
                          )}
                        </li>
                      ))}
                    </ul>
                  </div>
                )}

                {/* Uploaded evidence list */}
                <div className="space-y-2 border-t border-slate-100 pt-3">
                  <h3 className="text-xs font-semibold text-slate-800">
                    Uploaded Evidence ({currentRuleEvIds.length})
                  </h3>
                  {currentRuleEvIds.length === 0 ? (
                    <p className="text-xs text-slate-500">
                      No server-confirmed photos attached to this question yet.
                    </p>
                  ) : (
                    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                      {currentRuleEvIds.map((evId) => {
                        const meta = evidenceMeta[evId];
                        return (
                          <div
                            key={evId}
                            className="space-y-2 rounded-md border border-slate-200 bg-white p-2.5 text-xs"
                          >
                            <PrivateImage
                              kind="evidence"
                              id={evId}
                              privateUrl={meta?.private_url ?? null}
                              alt={`Uploaded evidence ${evId}`}
                              className="h-36 w-full rounded object-contain bg-slate-50"
                            />
                            <div className="flex items-center justify-between gap-2">
                              <span className="truncate font-mono text-[11px] text-slate-700">
                                {evId}
                                {meta ? ` · ${formatByteSize(meta.byte_size)}` : ""}
                              </span>
                              {isEditable && (
                                <button
                                  type="button"
                                  onClick={() => void handleUnlinkEvidence(evId)}
                                  className="inline-flex h-7 w-7 items-center justify-center rounded border border-slate-200 text-rose-700 hover:bg-rose-50"
                                  aria-label={`Remove ${evId} from draft`}
                                >
                                  <Trash size={13} weight="bold" aria-hidden="true" />
                                </button>
                              )}
                            </div>
                            {meta && meta.quality_warnings.length > 0 && (
                              <ul className="space-y-0.5 rounded bg-amber-50 p-1.5 text-[11px] text-amber-950">
                                {meta.quality_warnings.map((w, i) => (
                                  <li key={`${w.code}-${i}`}>{w.guidance}</li>
                                ))}
                              </ul>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  )}
                </div>

                {/* Eligible N/A request */}
                {isEditable && currentRuleDetail?.na_eligible && (
                  <div className="space-y-2 border-t border-slate-100 pt-3">
                    <label
                      htmlFor={`na-reason-${currentRule.rule_id}`}
                      className="block text-xs font-semibold text-slate-800"
                    >
                      Optional N/A Request Reason (eligible rule)
                    </label>
                    <div className="flex flex-col gap-2 sm:flex-row">
                      <input
                        id={`na-reason-${currentRule.rule_id}`}
                        type="text"
                        defaultValue={currentNa?.reason ?? ""}
                        placeholder="Explain why this question does not apply at this outlet..."
                        onBlur={(e) => {
                          if (e.target.value !== (currentNa?.reason ?? "")) {
                            void handleNaReasonSave(currentRule.rule_id, e.target.value);
                          }
                        }}
                        className="flex-1 rounded-md border border-slate-300 px-3 py-2 text-xs text-slate-900"
                      />
                    </div>
                  </div>
                )}
              </article>
            )}

            {/* Final deliberate submission bar */}
            {isEditable && (
              <section className="flex flex-col gap-3 rounded-lg border border-slate-200 bg-white p-4 sm:flex-row sm:items-center sm:justify-between">
                <div className="text-xs text-slate-700">
                  {progressStats.blockers.length === 0 ? (
                    <p className="font-medium text-emerald-800">
                      All required questions are ready. Review and submit once to freeze this package.
                    </p>
                  ) : (
                    <p>
                      <span className="font-semibold text-amber-900">
                        {progressStats.blockers.length} blocker(s) remaining:
                      </span>{" "}
                      {progressStats.blockers.slice(0, 2).join(" · ")}
                      {progressStats.blockers.length > 2 ? " …" : ""}
                    </p>
                  )}
                </div>
                <button
                  type="button"
                  disabled={progressStats.blockers.length > 0 || submitting}
                  onClick={() => {
                    setSubmitIdemKey(createIdempotencyKey("subv3"));
                    setSubmitOpen(true);
                  }}
                  className="inline-flex min-h-[44px] shrink-0 items-center justify-center gap-2 rounded-md bg-blue-600 px-5 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  <PaperPlaneTilt size={17} weight="bold" aria-hidden="true" />
                  <span>
                    {audit.status === "retake_requested"
                      ? "Submit Retake Package"
                      : "Review & Final Submit"}
                  </span>
                </button>
              </section>
            )}
          </section>
        </div>
      )}

      {/* Dealer Reports & Timeline */}
      <AuditReportsPanel
        auditId={audit.audit_id}
        role="DEALER"
        auditStatus={audit.status}
        refreshKey={historyRefreshKey}
      />
      <AuditHistoryPanel
        auditId={audit.audit_id}
        refreshKey={historyRefreshKey}
      />

      <ConfirmDialog
        open={submitOpen}
        title="Confirm final checklist submission"
        description={`Submitting freezes ${progressStats.totalCount} required question(s) across your finalized upload batches and notifies the assigned auditor. Duplicate clicks safely replay the same submission key.`}
        confirmLabel="Submit Checklist Now"
        busy={submitting}
        onConfirm={() => void handleFinalSubmit()}
        onCancel={() => {
          if (!submitting) {
            setSubmitOpen(false);
          }
        }}
      />
    </div>
  );
}
