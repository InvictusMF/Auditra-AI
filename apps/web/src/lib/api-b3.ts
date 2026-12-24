import {
  buildProxyUrl,
  getRegisteredCsrfToken,
  notifyRegisteredSessionExpired,
  refreshRegisteredCsrfToken,
  type RequestOptions,
} from "./api";
import {
  parseChecklistRule,
  parsePaginatedResponse,
  parseStructuredApiError,
  parseUploadedEvidenceB2,
  type ChecklistRuleDto,
  type PaginatedResponse,
  type UploadedEvidenceB2Dto,
} from "./contracts-b2";
import {
  formatStrongEtag,
  parseAnalysisJobV3,
  parseAnalysisJobV3List,
  parseAnalyticsCategories,
  parseAnalyticsCorrectiveActions,
  parseAnalyticsDrilldown,
  parseAnalyticsOverview,
  parseAnalyticsRankings,
  parseAnalyticsTrends,
  parseApprovalPreview,
  parseBaselineApprovalReceipt,
  parseCapturePlan,
  parseChecklistImportPreview,
  parseChecklistImportResult,
  parseChecklistVersionDiff,
  parseConsentRecord,
  parseCorrectiveTask,
  parseCorrectiveTaskList,
  parseNotification,
  parseNotificationsList,
  parsePrivacyClearanceStatus,
  parseReportSnapshot,
  parseReportSnapshotList,
  parseReuseCandidate,
  parseSimulateScoreResponse,
  parseStrongEtagRevision,
  parseSubmissionEvidenceLink,
  parseSupersedeAuditResponse,
  parseTaskDecisionReceipt,
  parseUploadBatch,
  parseUploadIntent,
  type AnalysisJobV3Dto,
  type AnalyticsCategoryRowDto,
  type AnalyticsCorrectiveActionsDto,
  type AnalyticsDrilldownRowDto,
  type AnalyticsOverviewDto,
  type AnalyticsRankingsDto,
  type AnalyticsTrendRowDto,
  type ApprovalPreviewDto,
  type BaselineApprovalReceiptDto,
  type CapturePlanDto,
  type ChecklistImportPreviewDto,
  type ChecklistImportResultDto,
  type ChecklistVersionDiffDto,
  type ConsentDecision,
  type ConsentRecordDto,
  type CorrectiveTaskDto,
  type CorrectiveTaskSpecInput,
  type MaskRegionDto,
  type NotificationDto,
  type NotificationsListDto,
  type PrivacyClearanceDecision,
  type PrivacyClearanceStatusDto,
  type ReportAudience,
  type ReportSnapshotDto,
  type ReportStage,
  type ReuseCandidateDto,
  type ReuseDisposition,
  type SimulateScoreResponseDto,
  type SubmissionEvidenceLinkDto,
  type SupersedeAuditResponseDto,
  type TaskDecisionReceiptDto,
  type UploadBatchDto,
  type UploadIntentDto,
  type UploadMode,
  type VerificationMode,
  type AnswerTypeStatus,
} from "./contracts-b3";

export type B3ErrorCategory =
  | "session_expired"
  | "csrf_error"
  | "forbidden"
  | "not_found"
  | "conflict"
  | "idempotency_conflict"
  | "stale_revision"
  | "expired_grant"
  | "payload_too_large"
  | "unsupported_media"
  | "validation"
  | "rate_limited"
  | "server_error"
  | "http_error";

export type B3ApiResult<T> =
  | {
      kind: "ok";
      httpStatus: number;
      payload: T;
      etag: string | null;
      revision: number | null;
      idempotentReplay: boolean;
      requestId: string | null;
    }
  | {
      kind: "http_error";
      httpStatus: number;
      category: B3ErrorCategory;
      code: string | null;
      message: string;
      detail: string | null;
      requestId: string | null;
      retryAfterSeconds: number | null;
    }
  | {
      kind: "invalid_payload";
      httpStatus: number;
      message: string;
    }
  | {
      kind: "network_error";
      message: string;
      aborted: boolean;
      timedOut: boolean;
    };

const B3_REQUEST_TIMEOUT_MS = 15_000;
const B3_UPLOAD_TIMEOUT_MS = 60_000;
const B3_REPORT_TIMEOUT_MS = 30_000;

export function createIdempotencyKey(prefix: string = "cmd"): string {
  const safePrefix = prefix.replace(/[^a-zA-Z0-9_-]/g, "").slice(0, 16) || "cmd";
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return `${safePrefix}_${crypto.randomUUID()}`;
  }
  const fallback = `${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 12)}`;
  return `${safePrefix}_${fallback}`;
}

function buildQuery(params: Record<string, string | number | boolean | null | undefined>): string {
  const sp = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && String(value).trim() !== "") {
      sp.set(key, String(value));
    }
  }
  const str = sp.toString();
  return str ? `?${str}` : "";
}

function createLinkedAbort(
  externalSignal: AbortSignal | undefined,
  timeoutMs: number,
): { signal: AbortSignal; wasTimedOut: () => boolean; cleanup: () => void } {
  const controller = new AbortController();
  let timedOut = false;
  const onExternalAbort = () => controller.abort();
  if (externalSignal) {
    if (externalSignal.aborted) {
      controller.abort();
    } else {
      externalSignal.addEventListener("abort", onExternalAbort, { once: true });
    }
  }
  const timer = setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, timeoutMs);
  return {
    signal: controller.signal,
    wasTimedOut: () => timedOut,
    cleanup: () => {
      clearTimeout(timer);
      if (externalSignal) {
        externalSignal.removeEventListener("abort", onExternalAbort);
      }
    },
  };
}

function parseRetryAfter(headerVal: string | null): number | null {
  if (!headerVal) {
    return null;
  }
  const secs = Number(headerVal.trim());
  return Number.isFinite(secs) && secs >= 0 ? Math.ceil(secs) : null;
}

function classifyB3Error(
  httpStatus: number,
  code: string | null,
  detail: string | null,
  contextLabel: string,
): { category: B3ErrorCategory; message: string } {
  const upperCode = (code ?? "").toUpperCase();
  const lowerDetail = (detail ?? "").toLowerCase();

  if (httpStatus === 401) {
    return {
      category: "session_expired",
      message: "Your session has expired or was revoked. Sign in again to continue.",
    };
  }
  if (httpStatus === 403) {
    if (upperCode.includes("CSRF") || lowerDetail.includes("csrf")) {
      return {
        category: "csrf_error",
        message:
          "Security verification token expired. Token refreshed — review your input and explicitly retry.",
      };
    }
    return {
      category: "forbidden",
      message:
        detail ?? `${contextLabel} is not permitted for your account (HTTP 403).`,
    };
  }
  if (httpStatus === 404) {
    return {
      category: "not_found",
      message: detail ?? `${contextLabel} is unavailable or was not found (HTTP 404).`,
    };
  }
  if (httpStatus === 412) {
    return {
      category: "stale_revision",
      message:
        detail ??
        `${contextLabel} is out of date because the record changed. Your unsent edits are preserved — reload and reconcile before retrying.`,
    };
  }
  if (httpStatus === 410) {
    return {
      category: "expired_grant",
      message:
        detail ??
        `${contextLabel} has expired. Issue a fresh upload grant or refresh the page.`,
    };
  }
  if (httpStatus === 409) {
    if (upperCode.includes("IDEMPOTENCY")) {
      return {
        category: "idempotency_conflict",
        message:
          detail ??
          "This retry used the same request key with changed input. Review the current state and submit as a new command.",
      };
    }
    return {
      category: "conflict",
      message:
        detail ?? `${contextLabel} conflicted with the current server state (HTTP 409).`,
    };
  }
  if (httpStatus === 413) {
    return {
      category: "payload_too_large",
      message:
        detail ?? `${contextLabel} exceeded the 10 MiB size limit (HTTP 413).`,
    };
  }
  if (httpStatus === 415) {
    return {
      category: "unsupported_media",
      message:
        detail ?? `${contextLabel} rejected an unsupported file format (HTTP 415).`,
    };
  }
  if (httpStatus === 422 || httpStatus === 400) {
    return {
      category: "validation",
      message: detail ?? `${contextLabel} failed validation (HTTP ${httpStatus}).`,
    };
  }
  if (httpStatus === 429) {
    return {
      category: "rate_limited",
      message:
        detail ?? "Too many requests. Wait briefly before retrying explicitly.",
    };
  }
  if (httpStatus >= 500) {
    return {
      category: "server_error",
      message:
        detail ?? `${contextLabel} encountered a server error (HTTP ${httpStatus}).`,
    };
  }
  return {
    category: "http_error",
    message: detail ?? `${contextLabel} returned HTTP ${httpStatus}.`,
  };
}

async function requestB3<T>(params: {
  method: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  path: string;
  contextLabel: string;
  parse: (raw: unknown) => T | null;
  body?: unknown;
  ifMatchRevision?: number;
  idempotencyKey?: string;
  expectedStatuses?: number[];
  timeoutMs?: number;
  signal?: AbortSignal;
}): Promise<B3ApiResult<T>> {
  const linked = createLinkedAbort(
    params.signal,
    params.timeoutMs ?? B3_REQUEST_TIMEOUT_MS,
  );
  const headers: Record<string, string> = { Accept: "application/json" };

  let reqBody: BodyInit | undefined;
  if (params.body instanceof FormData) {
    reqBody = params.body;
  } else if (params.body !== undefined) {
    headers["Content-Type"] = "application/json";
    reqBody = JSON.stringify(params.body);
  }

  if (params.method !== "GET") {
    const csrf = getRegisteredCsrfToken();
    if (csrf) {
      headers["X-CSRF-Token"] = csrf;
    }
  }
  if (params.ifMatchRevision !== undefined) {
    headers["If-Match"] = formatStrongEtag(params.ifMatchRevision);
  }
  if (params.idempotencyKey) {
    headers["Idempotency-Key"] = params.idempotencyKey;
  }

  try {
    const response = await fetch(buildProxyUrl(params.path), {
      method: params.method,
      credentials: "include",
      cache: "no-store",
      headers,
      body: reqBody,
      signal: linked.signal,
    });

    const etag = response.headers.get("etag");
    const revision = parseStrongEtagRevision(etag);
    const idempotentReplay =
      response.headers.get("x-idempotent-replay")?.toLowerCase() === "true";
    const requestId = response.headers.get("x-request-id");

    if (response.status === 204) {
      if (params.expectedStatuses && !params.expectedStatuses.includes(204)) {
        return {
          kind: "invalid_payload",
          httpStatus: 204,
          message: `${params.contextLabel} returned an unexpected 204 response.`,
        };
      }
      return {
        kind: "ok",
        httpStatus: 204,
        payload: params.parse(null) as T,
        etag,
        revision,
        idempotentReplay,
        requestId,
      };
    }

    let hasJson = false;
    let parsedJson: unknown = null;
    try {
      const text = await response.text();
      if (text.trim().length > 0) {
        parsedJson = JSON.parse(text) as unknown;
        hasJson = true;
      }
    } catch {
      hasJson = false;
    }

    const okStatus = params.expectedStatuses
      ? params.expectedStatuses.includes(response.status)
      : response.ok;

    if (!okStatus) {
      const structured = hasJson ? parseStructuredApiError(parsedJson) : null;
      const classified = classifyB3Error(
        response.status,
        structured?.code ?? null,
        structured?.sanitized_message ?? null,
        params.contextLabel,
      );
      if (classified.category === "session_expired") {
        notifyRegisteredSessionExpired();
      } else if (classified.category === "csrf_error") {
        await refreshRegisteredCsrfToken();
      }
      return {
        kind: "http_error",
        httpStatus: response.status,
        category: classified.category,
        code: structured?.code ?? null,
        message: classified.message,
        detail: structured?.sanitized_message ?? null,
        requestId: structured?.request_id ?? requestId,
        retryAfterSeconds: parseRetryAfter(response.headers.get("retry-after")),
      };
    }

    if (!hasJson) {
      return {
        kind: "invalid_payload",
        httpStatus: response.status,
        message: `${params.contextLabel} returned an empty or non-JSON response.`,
      };
    }

    const dto = params.parse(parsedJson);
    if (dto === null) {
      return {
        kind: "invalid_payload",
        httpStatus: response.status,
        message: `${params.contextLabel} returned data that did not match the expected Batch 3 contract.`,
      };
    }

    return {
      kind: "ok",
      httpStatus: response.status,
      payload: dto,
      etag,
      revision,
      idempotentReplay,
      requestId,
    };
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") {
      return {
        kind: "network_error",
        aborted: !linked.wasTimedOut(),
        timedOut: linked.wasTimedOut(),
        message: linked.wasTimedOut()
          ? `${params.contextLabel} timed out before the server responded.`
          : `${params.contextLabel} was cancelled.`,
      };
    }
    return {
      kind: "network_error",
      aborted: false,
      timedOut: false,
      message: `Unable to reach the server while ${params.contextLabel.toLowerCase()}. Check connectivity and retry.`,
    };
  } finally {
    linked.cleanup();
  }
}

// ---------- Admin Checklist Import, Diff & Rule Approvals ----------

export function previewChecklistImport(
  file: File,
  options?: RequestOptions,
): Promise<B3ApiResult<ChecklistImportPreviewDto>> {
  const form = new FormData();
  form.append("file", file);
  return requestB3({
    method: "POST",
    path: "/api/v1/admin/checklists/import/preview",
    contextLabel: "Previewing checklist import",
    body: form,
    parse: parseChecklistImportPreview,
    timeoutMs: options?.timeoutMs ?? B3_UPLOAD_TIMEOUT_MS,
    signal: options?.signal,
  });
}

export function commitChecklistImport(
  params: {
    file: File;
    checklistId?: string;
    version: string;
    title: string;
    description?: string;
    allowDuplicateFingerprint?: boolean;
  },
  options?: RequestOptions,
): Promise<B3ApiResult<ChecklistImportResultDto>> {
  const form = new FormData();
  form.append("file", params.file);
  if (params.checklistId?.trim()) {
    form.append("checklist_id", params.checklistId.trim());
  }
  form.append("version", params.version.trim());
  form.append("title", params.title.trim());
  if (params.description?.trim()) {
    form.append("description", params.description.trim());
  }
  form.append(
    "allow_duplicate_fingerprint",
    params.allowDuplicateFingerprint ? "true" : "false",
  );
  return requestB3({
    method: "POST",
    path: "/api/v1/admin/checklists/import",
    contextLabel: "Importing checklist draft",
    body: form,
    parse: parseChecklistImportResult,
    expectedStatuses: [201],
    timeoutMs: options?.timeoutMs ?? B3_UPLOAD_TIMEOUT_MS,
    signal: options?.signal,
  });
}

export function getChecklistVersionDiff(
  checklistId: string,
  targetVersion: string,
  compareToVersion: string,
  options?: RequestOptions,
): Promise<B3ApiResult<ChecklistVersionDiffDto>> {
  const qs = buildQuery({ compare_to: compareToVersion });
  return requestB3({
    method: "GET",
    path: `/api/v1/admin/checklists/${encodeURIComponent(checklistId)}/versions/${encodeURIComponent(targetVersion)}/diff${qs}`,
    contextLabel: "Comparing checklist versions",
    parse: parseChecklistVersionDiff,
    signal: options?.signal,
    timeoutMs: options?.timeoutMs,
  });
}

export function resolveChecklistRuleAnswerType(
  params: {
    checklistId: string;
    version: string;
    ruleId: string;
    verificationMode: VerificationMode;
    answerTypeStatus?: AnswerTypeStatus;
    ifMatchRevision: number;
  },
  options?: RequestOptions,
): Promise<B3ApiResult<ChecklistRuleDto>> {
  return requestB3({
    method: "PATCH",
    path: `/api/v1/admin/checklists/${encodeURIComponent(params.checklistId)}/versions/${encodeURIComponent(params.version)}/rules/${encodeURIComponent(params.ruleId)}/answer-type`,
    contextLabel: "Confirming rule answer type",
    body: {
      verification_mode: params.verificationMode,
      answer_type_status: params.answerTypeStatus ?? "confirmed",
    },
    ifMatchRevision: params.ifMatchRevision,
    parse: parseChecklistRule,
    signal: options?.signal,
    timeoutMs: options?.timeoutMs,
  });
}

export function approveChecklistRuleReference(
  params: {
    checklistId: string;
    version: string;
    ruleId: string;
    referenceImageId: string;
    ifMatchRevision: number;
  },
  options?: RequestOptions,
): Promise<B3ApiResult<ChecklistRuleDto>> {
  return requestB3({
    method: "POST",
    path: `/api/v1/admin/checklists/${encodeURIComponent(params.checklistId)}/versions/${encodeURIComponent(params.version)}/rules/${encodeURIComponent(params.ruleId)}/reference-approvals`,
    contextLabel: "Approving reference image",
    body: { reference_image_id: params.referenceImageId },
    ifMatchRevision: params.ifMatchRevision,
    parse: parseChecklistRule,
    signal: options?.signal,
    timeoutMs: options?.timeoutMs,
  });
}

export function createAdminAuditV3(
  payload: {
    outlet_id: string;
    checklist_id: string;
    checklist_version: string;
    assigned_auditor_user_id: string;
    due_at: string;
    lifecycle_version: "v2" | "v3";
  },
  options?: RequestOptions,
): Promise<B3ApiResult<{ audit_id: string; status: string; revision?: number; lifecycle_version?: string }>> {
  return requestB3({
    method: "POST",
    path: "/api/v1/audits",
    contextLabel: "Assigning audit",
    body: payload,
    expectedStatuses: [201],
    parse: (raw) => {
      if (typeof raw !== "object" || raw === null) {
        return null;
      }
      const rec = raw as Record<string, unknown>;
      if (typeof rec.audit_id !== "string" || typeof rec.status !== "string") {
        return null;
      }
      return {
        audit_id: rec.audit_id,
        status: rec.status,
        revision: typeof rec.revision === "number" ? rec.revision : undefined,
        lifecycle_version:
          typeof rec.lifecycle_version === "string" ? rec.lifecycle_version : undefined,
      };
    },
    signal: options?.signal,
    timeoutMs: options?.timeoutMs,
  });
}

export function supersedeUnscorableAudit(
  params: {
    auditId: string;
    reason: string;
    newDueAtUtc: string;
    checklistVersion?: string;
    ifMatchRevision: number;
    idempotencyKey: string;
  },
  options?: RequestOptions,
): Promise<B3ApiResult<SupersedeAuditResponseDto>> {
  const body: Record<string, unknown> = {
    reason: params.reason.trim(),
    new_due_at: params.newDueAtUtc,
  };
  if (params.checklistVersion?.trim()) {
    body.checklist_version = params.checklistVersion.trim();
  }
  return requestB3({
    method: "POST",
    path: `/api/v1/audits/${encodeURIComponent(params.auditId)}/supersede`,
    contextLabel: "Replacing unscorable audit",
    body,
    ifMatchRevision: params.ifMatchRevision,
    idempotencyKey: params.idempotencyKey,
    parse: parseSupersedeAuditResponse,
    signal: options?.signal,
    timeoutMs: options?.timeoutMs,
  });
}

// ---------- Dealer Capture Plan, Consent & Multi-Batch Uploads ----------

export function getAuditCapturePlan(
  auditId: string,
  options?: RequestOptions,
): Promise<B3ApiResult<CapturePlanDto>> {
  return requestB3({
    method: "GET",
    path: `/api/v1/audits/${encodeURIComponent(auditId)}/capture-plan`,
    contextLabel: "Loading capture plan",
    parse: parseCapturePlan,
    signal: options?.signal,
    timeoutMs: options?.timeoutMs,
  });
}

export function recordAuditConsent(
  params: {
    auditId: string;
    decision: ConsentDecision;
    consentVersion?: string;
    note?: string;
    ifMatchRevision: number;
    idempotencyKey: string;
  },
  options?: RequestOptions,
): Promise<B3ApiResult<ConsentRecordDto>> {
  return requestB3({
    method: "POST",
    path: `/api/v1/audits/${encodeURIComponent(params.auditId)}/consent`,
    contextLabel: "Recording privacy consent",
    body: {
      decision: params.decision,
      consent_version: params.consentVersion ?? "v1.0",
      note: params.note?.trim() || undefined,
    },
    ifMatchRevision: params.ifMatchRevision,
    idempotencyKey: params.idempotencyKey,
    expectedStatuses: [200, 201],
    parse: parseConsentRecord,
    signal: options?.signal,
    timeoutMs: options?.timeoutMs,
  });
}

export function createUploadBatch(
  auditId: string,
  purpose: "submission" | "correction_proof" = "submission",
  options?: RequestOptions,
): Promise<B3ApiResult<UploadBatchDto>> {
  return requestB3({
    method: "POST",
    path: `/api/v1/audits/${encodeURIComponent(auditId)}/upload-batches`,
    contextLabel: "Creating upload batch",
    body: { purpose },
    expectedStatuses: [201],
    parse: parseUploadBatch,
    signal: options?.signal,
    timeoutMs: options?.timeoutMs,
  });
}

export function getUploadBatch(
  auditId: string,
  batchId: string,
  options?: RequestOptions,
): Promise<B3ApiResult<UploadBatchDto>> {
  return requestB3({
    method: "GET",
    path: `/api/v1/audits/${encodeURIComponent(auditId)}/upload-batches/${encodeURIComponent(batchId)}`,
    contextLabel: "Refreshing upload batch",
    parse: parseUploadBatch,
    signal: options?.signal,
    timeoutMs: options?.timeoutMs,
  });
}

export function createUploadIntent(
  params: {
    auditId: string;
    batchId: string;
    batchRevision: number;
    ruleId: string;
    viewSlotId?: string | null;
    uploadMode?: UploadMode;
    declaredMediaType: "image/jpeg" | "image/png";
    declaredByteSize: number;
    declaredSha256Hex: string;
    supersedesIntentId?: string | null;
    idempotencyKey: string;
  },
  options?: RequestOptions,
): Promise<B3ApiResult<UploadIntentDto>> {
  const body: Record<string, unknown> = {
    batch_id: params.batchId,
    batch_revision: params.batchRevision,
    rule_id: params.ruleId,
    upload_mode: params.uploadMode ?? "local_multipart",
    declared_media_type: params.declaredMediaType,
    declared_byte_size: params.declaredByteSize,
    declared_sha256_hex: params.declaredSha256Hex,
  };
  if (params.viewSlotId) {
    body.view_slot_id = params.viewSlotId;
  }
  if (params.supersedesIntentId) {
    body.supersedes_intent_id = params.supersedesIntentId;
  }
  return requestB3({
    method: "POST",
    path: `/api/v1/audits/${encodeURIComponent(params.auditId)}/upload-intents`,
    contextLabel: "Creating upload intent",
    body,
    idempotencyKey: params.idempotencyKey,
    expectedStatuses: [200, 201],
    parse: parseUploadIntent,
    signal: options?.signal,
    timeoutMs: options?.timeoutMs,
  });
}

export function finalizeUploadIntent(
  params: {
    auditId: string;
    intentId: string;
    file?: File;
    ifMatchBatchRevision?: number;
    idempotencyKey: string;
  },
  options?: RequestOptions,
): Promise<B3ApiResult<UploadedEvidenceB2Dto>> {
  let body: FormData | undefined;
  if (params.file) {
    body = new FormData();
    body.append("file", params.file);
  }
  return requestB3({
    method: "POST",
    path: `/api/v1/audits/${encodeURIComponent(params.auditId)}/upload-intents/${encodeURIComponent(params.intentId)}/finalize`,
    contextLabel: "Finalizing uploaded photograph",
    body,
    ifMatchRevision: params.ifMatchBatchRevision,
    idempotencyKey: params.idempotencyKey,
    expectedStatuses: [200, 201],
    parse: parseUploadedEvidenceB2,
    timeoutMs: options?.timeoutMs ?? B3_UPLOAD_TIMEOUT_MS,
    signal: options?.signal,
  });
}

/**
 * Direct signed PUT upload to an approved short-lived destination.
 * Sends zero app cookies, CSRF tokens, or Authorization headers, disables redirects,
 * and never logs or exposes the signed URL.
 */
export async function uploadToSignedPutUrl(params: {
  uploadUrl: string;
  requiredHeaders: Record<string, string>;
  file: Blob;
  signal?: AbortSignal;
}): Promise<{ ok: true } | { ok: false; status: number | null; message: string }> {
  let parsedUrl: URL;
  try {
    parsedUrl = new URL(params.uploadUrl);
  } catch {
    return { ok: false, status: null, message: "Upload destination URL is malformed." };
  }
  if (parsedUrl.protocol !== "https:" && parsedUrl.protocol !== "http:") {
    return { ok: false, status: null, message: "Upload destination uses an unsupported protocol." };
  }

  const safeHeaders = new Headers();
  const forbiddenHeaderNames = new Set([
    "cookie",
    "authorization",
    "x-csrf-token",
    "x-auditra-user-id",
  ]);
  for (const [k, v] of Object.entries(params.requiredHeaders)) {
    if (!forbiddenHeaderNames.has(k.toLowerCase())) {
      safeHeaders.set(k, v);
    }
  }

  try {
    const res = await fetch(parsedUrl.toString(), {
      method: "PUT",
      credentials: "omit",
      redirect: "manual",
      headers: safeHeaders,
      body: params.file,
      signal: params.signal,
    });
    if (res.status >= 300 && res.status < 400) {
      return {
        ok: false,
        status: res.status,
        message: "Storage upload destination redirected unexpectedly.",
      };
    }
    if (!res.ok) {
      return {
        ok: false,
        status: res.status,
        message: `Direct storage upload failed (HTTP ${res.status}). Check receipt before retrying.`,
      };
    }
    return { ok: true };
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") {
      return { ok: false, status: null, message: "Direct upload was cancelled." };
    }
    return {
      ok: false,
      status: null,
      message: "Direct storage upload was interrupted. Check batch status before retrying.",
    };
  }
}

export function linkEvidenceViews(
  params: {
    auditId: string;
    evidenceId: string;
    ruleId: string;
    viewSlotIds: string[];
  },
  options?: RequestOptions,
): Promise<B3ApiResult<SubmissionEvidenceLinkDto[]>> {
  return requestB3({
    method: "POST",
    path: `/api/v1/audits/${encodeURIComponent(params.auditId)}/evidence/${encodeURIComponent(params.evidenceId)}/link-views`,
    contextLabel: "Linking photograph to required view slots",
    body: {
      rule_id: params.ruleId,
      view_slot_ids: params.viewSlotIds,
    },
    parse: (raw) => {
      if (!Array.isArray(raw)) {
        return null;
      }
      const items = raw
        .map(parseSubmissionEvidenceLink)
        .filter((x): x is SubmissionEvidenceLinkDto => x !== null);
      return items.length === raw.length ? items : null;
    },
    signal: options?.signal,
    timeoutMs: options?.timeoutMs,
  });
}

export function unlinkDraftEvidence(
  auditId: string,
  evidenceId: string,
  options?: RequestOptions,
): Promise<B3ApiResult<null>> {
  return requestB3({
    method: "DELETE",
    path: `/api/v1/audits/${encodeURIComponent(auditId)}/draft/evidence/${encodeURIComponent(evidenceId)}`,
    contextLabel: "Removing draft photograph link",
    expectedStatuses: [204],
    parse: () => null,
    signal: options?.signal,
    timeoutMs: options?.timeoutMs,
  });
}

export function submitAuditV3(
  params: {
    auditId: string;
    submissionType: "initial" | "retake";
    ifMatchRevision: number;
    idempotencyKey: string;
  },
  options?: RequestOptions,
): Promise<B3ApiResult<{
  submission_id: string;
  audit_id: string;
  submission_version: number;
  submission_type: string;
  status: string;
  submitted_at: string;
  analysis_job_ids: string[];
}>> {
  return requestB3({
    method: "POST",
    path: `/api/v1/audits/${encodeURIComponent(params.auditId)}/submissions`,
    contextLabel: "Submitting final checklist",
    body: {
      submission_type: params.submissionType,
      idempotency_key: params.idempotencyKey,
    },
    ifMatchRevision: params.ifMatchRevision,
    idempotencyKey: params.idempotencyKey,
    expectedStatuses: [200, 202],
    parse: (raw) => {
      if (typeof raw !== "object" || raw === null) {
        return null;
      }
      const r = raw as Record<string, unknown>;
      if (
        typeof r.submission_id !== "string" ||
        typeof r.audit_id !== "string" ||
        typeof r.submission_version !== "number" ||
        typeof r.submitted_at !== "string"
      ) {
        return null;
      }
      return {
        submission_id: r.submission_id,
        audit_id: r.audit_id,
        submission_version: r.submission_version,
        submission_type: typeof r.submission_type === "string" ? r.submission_type : params.submissionType,
        status: typeof r.status === "string" ? r.status : "submitted",
        submitted_at: r.submitted_at,
        analysis_job_ids: Array.isArray(r.analysis_job_ids)
          ? r.analysis_job_ids.filter((x): x is string => typeof x === "string")
          : [],
      };
    },
    signal: options?.signal,
    timeoutMs: options?.timeoutMs,
  });
}

// ---------- Auditor Reuse, Approval Preview, Atomic Complete & Simulation ----------

export function listReuseCandidates(
  auditId: string,
  options?: RequestOptions,
): Promise<B3ApiResult<ReuseCandidateDto[]>> {
  return requestB3({
    method: "GET",
    path: `/api/v1/audits/${encodeURIComponent(auditId)}/reuse-candidates`,
    contextLabel: "Loading reuse review signals",
    parse: (raw) => {
      if (!Array.isArray(raw)) {
        return null;
      }
      const parsed = raw
        .map(parseReuseCandidate)
        .filter((x): x is ReuseCandidateDto => x !== null);
      return parsed.length === raw.length ? parsed : null;
    },
    signal: options?.signal,
    timeoutMs: options?.timeoutMs,
  });
}

export function resolveReuseCandidate(
  params: {
    auditId: string;
    candidateId: string;
    disposition: Exclude<ReuseDisposition, "pending_review">;
    dispositionNote?: string;
  },
  options?: RequestOptions,
): Promise<B3ApiResult<ReuseCandidateDto>> {
  return requestB3({
    method: "POST",
    path: `/api/v1/audits/${encodeURIComponent(params.auditId)}/reuse-candidates/${encodeURIComponent(params.candidateId)}/disposition`,
    contextLabel: "Recording reuse disposition",
    body: {
      disposition: params.disposition,
      disposition_note: params.dispositionNote?.trim() || undefined,
    },
    parse: parseReuseCandidate,
    signal: options?.signal,
    timeoutMs: options?.timeoutMs,
  });
}

export function getApprovalPreview(
  auditId: string,
  options?: RequestOptions,
): Promise<B3ApiResult<ApprovalPreviewDto>> {
  return requestB3({
    method: "GET",
    path: `/api/v1/audits/${encodeURIComponent(auditId)}/approval-preview`,
    contextLabel: "Loading baseline approval preview",
    parse: parseApprovalPreview,
    signal: options?.signal,
    timeoutMs: options?.timeoutMs,
  });
}

export function completeReviewV3(
  params: {
    auditId: string;
    summaryNote?: string;
    taskSpecs?: CorrectiveTaskSpecInput[];
    ifMatchRevision: number;
    idempotencyKey: string;
  },
  options?: RequestOptions,
): Promise<B3ApiResult<BaselineApprovalReceiptDto>> {
  const body: Record<string, unknown> = {};
  if (params.summaryNote?.trim()) {
    body.summary_note = params.summaryNote.trim();
  }
  if (params.taskSpecs !== undefined) {
    body.task_specs = params.taskSpecs;
  }
  return requestB3({
    method: "POST",
    path: `/api/v1/audits/${encodeURIComponent(params.auditId)}/complete-review`,
    contextLabel: "Approving audit baseline",
    body,
    ifMatchRevision: params.ifMatchRevision,
    idempotencyKey: params.idempotencyKey,
    parse: parseBaselineApprovalReceipt,
    signal: options?.signal,
    timeoutMs: options?.timeoutMs,
  });
}

export function getEvidencePrivacyStatus(
  auditId: string,
  evidenceId: string,
  options?: RequestOptions,
): Promise<B3ApiResult<PrivacyClearanceStatusDto>> {
  return requestB3({
    method: "GET",
    path: `/api/v1/audits/${encodeURIComponent(auditId)}/evidence/${encodeURIComponent(evidenceId)}/privacy`,
    contextLabel: "Loading evidence privacy clearance status",
    parse: parsePrivacyClearanceStatus,
    signal: options?.signal,
    timeoutMs: options?.timeoutMs,
  });
}

export function recordEvidencePrivacyClearance(
  params: {
    auditId: string;
    evidenceId: string;
    decision: PrivacyClearanceDecision;
    maskRegions: MaskRegionDto[];
    reason: string;
  },
  options?: RequestOptions,
): Promise<B3ApiResult<PrivacyClearanceStatusDto>> {
  return requestB3({
    method: "POST",
    path: `/api/v1/audits/${encodeURIComponent(params.auditId)}/evidence/${encodeURIComponent(params.evidenceId)}/privacy-clearance`,
    contextLabel: "Recording evidence privacy clearance",
    body: {
      decision: params.decision,
      mask_regions: params.maskRegions,
      reason: params.reason.trim(),
    },
    parse: parsePrivacyClearanceStatus,
    signal: options?.signal,
    timeoutMs: options?.timeoutMs,
  });
}

export function getReferencePrivacyStatus(
  referenceImageId: string,
  options?: RequestOptions,
): Promise<B3ApiResult<PrivacyClearanceStatusDto>> {
  return requestB3({
    method: "GET",
    path: `/api/v1/reference-images/${encodeURIComponent(referenceImageId)}/privacy`,
    contextLabel: "Loading reference privacy clearance status",
    parse: parsePrivacyClearanceStatus,
    signal: options?.signal,
    timeoutMs: options?.timeoutMs,
  });
}

export function recordReferencePrivacyClearance(
  params: {
    referenceImageId: string;
    decision: PrivacyClearanceDecision;
    maskRegions: MaskRegionDto[];
    reason: string;
  },
  options?: RequestOptions,
): Promise<B3ApiResult<PrivacyClearanceStatusDto>> {
  return requestB3({
    method: "POST",
    path: `/api/v1/reference-images/${encodeURIComponent(params.referenceImageId)}/privacy-clearance`,
    contextLabel: "Recording reference privacy clearance",
    body: {
      decision: params.decision,
      mask_regions: params.maskRegions,
      reason: params.reason.trim(),
    },
    parse: parsePrivacyClearanceStatus,
    signal: options?.signal,
    timeoutMs: options?.timeoutMs,
  });
}

export function simulateAuditScore(
  params: {
    auditId: string;
    overrides?: Array<{ rule_id: string; simulated_outcome: "pass" | "fail" | "not_applicable" }>;
    markTaskIdsVerified?: string[];
  },
  options?: RequestOptions,
): Promise<B3ApiResult<SimulateScoreResponseDto>> {
  return requestB3({
    method: "POST",
    path: `/api/v1/audits/${encodeURIComponent(params.auditId)}/simulate-score`,
    contextLabel: "Running read-only score simulation",
    body: {
      overrides: params.overrides ?? [],
      mark_task_ids_verified: params.markTaskIdsVerified ?? [],
    },
    parse: parseSimulateScoreResponse,
    signal: options?.signal,
    timeoutMs: options?.timeoutMs,
  });
}

// ---------- Corrective Tasks ----------

export function listCorrectiveTasks(
  filters: {
    audit_id?: string;
    outlet_id?: string;
    status?: string;
  } = {},
  options?: RequestOptions,
): Promise<B3ApiResult<CorrectiveTaskDto[]>> {
  const qs = buildQuery(filters);
  return requestB3({
    method: "GET",
    path: `/api/v1/tasks${qs}`,
    contextLabel: "Loading corrective tasks",
    parse: parseCorrectiveTaskList,
    signal: options?.signal,
    timeoutMs: options?.timeoutMs,
  });
}

export function getCorrectiveTask(
  taskId: string,
  options?: RequestOptions,
): Promise<B3ApiResult<CorrectiveTaskDto>> {
  return requestB3({
    method: "GET",
    path: `/api/v1/tasks/${encodeURIComponent(taskId)}`,
    contextLabel: "Loading corrective task",
    parse: parseCorrectiveTask,
    signal: options?.signal,
    timeoutMs: options?.timeoutMs,
  });
}

export function startCorrectiveTask(
  params: {
    taskId: string;
    ifMatchRevision: number;
    idempotencyKey: string;
  },
  options?: RequestOptions,
): Promise<B3ApiResult<CorrectiveTaskDto>> {
  return requestB3({
    method: "POST",
    path: `/api/v1/tasks/${encodeURIComponent(params.taskId)}/start`,
    contextLabel: "Starting corrective task",
    body: {},
    ifMatchRevision: params.ifMatchRevision,
    idempotencyKey: params.idempotencyKey,
    parse: parseCorrectiveTask,
    signal: options?.signal,
    timeoutMs: options?.timeoutMs,
  });
}

export function uploadTaskProofEvidence(
  taskId: string,
  file: File,
  options?: RequestOptions,
): Promise<B3ApiResult<UploadedEvidenceB2Dto>> {
  const form = new FormData();
  form.append("file", file);
  return requestB3({
    method: "POST",
    path: `/api/v1/tasks/${encodeURIComponent(taskId)}/proof-evidence`,
    contextLabel: "Uploading corrective proof photograph",
    body: form,
    expectedStatuses: [201],
    parse: parseUploadedEvidenceB2,
    timeoutMs: options?.timeoutMs ?? B3_UPLOAD_TIMEOUT_MS,
    signal: options?.signal,
  });
}

export function submitTaskProof(
  params: {
    taskId: string;
    evidenceIds: string[];
    note?: string;
    ifMatchRevision: number;
    idempotencyKey: string;
  },
  options?: RequestOptions,
): Promise<B3ApiResult<CorrectiveTaskDto>> {
  return requestB3({
    method: "POST",
    path: `/api/v1/tasks/${encodeURIComponent(params.taskId)}/proof`,
    contextLabel: "Submitting corrective proof",
    body: {
      evidence_ids: params.evidenceIds,
      note: params.note?.trim() || undefined,
    },
    ifMatchRevision: params.ifMatchRevision,
    idempotencyKey: params.idempotencyKey,
    parse: parseCorrectiveTask,
    signal: options?.signal,
    timeoutMs: options?.timeoutMs,
  });
}

export function decideTaskProof(
  params: {
    taskId: string;
    proofId: string;
    decision: "accept" | "reject";
    reason: string;
    ifMatchRevision: number;
    idempotencyKey: string;
  },
  options?: RequestOptions,
): Promise<B3ApiResult<TaskDecisionReceiptDto>> {
  return requestB3({
    method: "POST",
    path: `/api/v1/tasks/${encodeURIComponent(params.taskId)}/decision`,
    contextLabel: "Recording proof verification decision",
    body: {
      proof_id: params.proofId,
      decision: params.decision,
      reason: params.reason.trim(),
    },
    ifMatchRevision: params.ifMatchRevision,
    idempotencyKey: params.idempotencyKey,
    parse: parseTaskDecisionReceipt,
    signal: options?.signal,
    timeoutMs: options?.timeoutMs,
  });
}

export function reassignTaskOwner(
  params: {
    taskId: string;
    ownerUserId: string;
    reason: string;
    ifMatchRevision: number;
    idempotencyKey: string;
  },
  options?: RequestOptions,
): Promise<B3ApiResult<CorrectiveTaskDto>> {
  return requestB3({
    method: "POST",
    path: `/api/v1/tasks/${encodeURIComponent(params.taskId)}/reassign-owner`,
    contextLabel: "Reassigning corrective task owner",
    body: {
      owner_user_id: params.ownerUserId.trim(),
      reason: params.reason.trim(),
    },
    ifMatchRevision: params.ifMatchRevision,
    idempotencyKey: params.idempotencyKey,
    parse: parseCorrectiveTask,
    signal: options?.signal,
    timeoutMs: options?.timeoutMs,
  });
}

// ---------- Analytics ----------

export interface AnalyticsCohortFilters {
  checklist_id?: string;
  checklist_version?: string;
  region?: string;
  outlet_id?: string;
  start_date?: string;
  end_date?: string;
}

export function getAnalyticsOverview(
  filters: AnalyticsCohortFilters = {},
  options?: RequestOptions,
): Promise<B3ApiResult<AnalyticsOverviewDto>> {
  return requestB3({
    method: "GET",
    path: `/api/v1/analytics/overview${buildQuery({ ...filters })}`,
    contextLabel: "Loading analytics overview",
    parse: parseAnalyticsOverview,
    signal: options?.signal,
    timeoutMs: options?.timeoutMs,
  });
}

export function getAnalyticsCategories(
  filters: AnalyticsCohortFilters = {},
  options?: RequestOptions,
): Promise<B3ApiResult<AnalyticsCategoryRowDto[]>> {
  return requestB3({
    method: "GET",
    path: `/api/v1/analytics/categories${buildQuery({ ...filters })}`,
    contextLabel: "Loading failure categories",
    parse: parseAnalyticsCategories,
    signal: options?.signal,
    timeoutMs: options?.timeoutMs,
  });
}

export function getAnalyticsTrends(
  filters: AnalyticsCohortFilters = {},
  options?: RequestOptions,
): Promise<B3ApiResult<AnalyticsTrendRowDto[]>> {
  return requestB3({
    method: "GET",
    path: `/api/v1/analytics/trends${buildQuery({ ...filters })}`,
    contextLabel: "Loading score trends",
    parse: parseAnalyticsTrends,
    signal: options?.signal,
    timeoutMs: options?.timeoutMs,
  });
}

export function getAnalyticsRankings(
  filters: Omit<AnalyticsCohortFilters, "outlet_id"> = {},
  options?: RequestOptions,
): Promise<B3ApiResult<AnalyticsRankingsDto>> {
  return requestB3({
    method: "GET",
    path: `/api/v1/analytics/rankings${buildQuery({ ...filters })}`,
    contextLabel: "Loading outlet rankings",
    parse: parseAnalyticsRankings,
    signal: options?.signal,
    timeoutMs: options?.timeoutMs,
  });
}

export function getAnalyticsCorrectiveActions(
  outletId?: string,
  options?: RequestOptions,
): Promise<B3ApiResult<AnalyticsCorrectiveActionsDto>> {
  return requestB3({
    method: "GET",
    path: `/api/v1/analytics/corrective-actions${buildQuery({ outlet_id: outletId })}`,
    contextLabel: "Loading corrective action metrics",
    parse: parseAnalyticsCorrectiveActions,
    signal: options?.signal,
    timeoutMs: options?.timeoutMs,
  });
}

export function getAnalyticsDrilldown(
  filters: AnalyticsCohortFilters = {},
  options?: RequestOptions,
): Promise<B3ApiResult<AnalyticsDrilldownRowDto[]>> {
  return requestB3({
    method: "GET",
    path: `/api/v1/analytics/drilldown${buildQuery({ ...filters })}`,
    contextLabel: "Loading analytics drilldown",
    parse: parseAnalyticsDrilldown,
    signal: options?.signal,
    timeoutMs: options?.timeoutMs,
  });
}

// ---------- Notifications ----------

export function listNotifications(
  params: { unread_only?: boolean; limit?: number; offset?: number } = {},
  options?: RequestOptions,
): Promise<B3ApiResult<NotificationsListDto>> {
  return requestB3({
    method: "GET",
    path: `/api/v1/notifications${buildQuery(params)}`,
    contextLabel: "Loading notifications",
    parse: parseNotificationsList,
    signal: options?.signal,
    timeoutMs: options?.timeoutMs,
  });
}

export function getUnreadNotificationCount(
  options?: RequestOptions,
): Promise<B3ApiResult<{ unread_count: number }>> {
  return requestB3({
    method: "GET",
    path: "/api/v1/notifications/unread-count",
    contextLabel: "Checking unread alerts",
    parse: (raw) => {
      if (
        typeof raw === "object" &&
        raw !== null &&
        typeof (raw as { unread_count?: unknown }).unread_count === "number"
      ) {
        return {
          unread_count: Math.max(
            0,
            Math.floor((raw as { unread_count: number }).unread_count),
          ),
        };
      }
      return null;
    },
    signal: options?.signal,
    timeoutMs: options?.timeoutMs,
  });
}

export function markNotificationRead(
  notificationId: string,
  options?: RequestOptions,
): Promise<B3ApiResult<NotificationDto>> {
  return requestB3({
    method: "POST",
    path: `/api/v1/notifications/${encodeURIComponent(notificationId)}/read`,
    contextLabel: "Marking notification as read",
    body: {},
    parse: parseNotification,
    signal: options?.signal,
    timeoutMs: options?.timeoutMs,
  });
}

// ---------- Reports ----------

export function listAuditReports(
  auditId: string,
  options?: RequestOptions,
): Promise<B3ApiResult<ReportSnapshotDto[]>> {
  return requestB3({
    method: "GET",
    path: `/api/v1/audits/${encodeURIComponent(auditId)}/reports`,
    contextLabel: "Loading audit reports",
    parse: parseReportSnapshotList,
    signal: options?.signal,
    timeoutMs: options?.timeoutMs,
  });
}

export function generateAuditReport(
  params: {
    auditId: string;
    stage: ReportStage;
    audience: ReportAudience;
  },
  options?: RequestOptions,
): Promise<B3ApiResult<ReportSnapshotDto>> {
  return requestB3({
    method: "POST",
    path: `/api/v1/audits/${encodeURIComponent(params.auditId)}/reports`,
    contextLabel: "Requesting PDF snapshot",
    body: {
      stage: params.stage,
      audience: params.audience === "internal" ? "internal_auditor" : params.audience,
    },
    expectedStatuses: [200, 201, 202],
    parse: parseReportSnapshot,
    timeoutMs: options?.timeoutMs ?? B3_REPORT_TIMEOUT_MS,
    signal: options?.signal,
  });
}

export function retryAuditReport(
  reportId: string,
  options?: RequestOptions,
): Promise<B3ApiResult<ReportSnapshotDto>> {
  return requestB3({
    method: "POST",
    path: `/api/v1/reports/${encodeURIComponent(reportId)}/retry`,
    contextLabel: "Retrying PDF report generation",
    body: {},
    expectedStatuses: [200, 202],
    parse: parseReportSnapshot,
    timeoutMs: options?.timeoutMs ?? B3_REPORT_TIMEOUT_MS,
    signal: options?.signal,
  });
}

export async function downloadReportPdf(
  reportId: string,
  options?: RequestOptions,
): Promise<
  | { kind: "ok"; blob: Blob; filename: string }
  | { kind: "http_error"; httpStatus: number; message: string }
  | { kind: "network_error"; message: string; aborted: boolean }
> {
  const linked = createLinkedAbort(
    options?.signal,
    options?.timeoutMs ?? B3_REPORT_TIMEOUT_MS,
  );
  try {
    const response = await fetch(
      buildProxyUrl(`/api/v1/reports/${encodeURIComponent(reportId)}/download`),
      {
        method: "GET",
        credentials: "include",
        cache: "no-store",
        headers: { Accept: "application/pdf" },
        signal: linked.signal,
      },
    );
    if (!response.ok) {
      if (response.status === 401) {
        notifyRegisteredSessionExpired();
      }
      let msg = `Unable to download report PDF (HTTP ${response.status}).`;
      try {
        const json = (await response.json()) as unknown;
        const structured = parseStructuredApiError(json);
        if (structured.sanitized_message) {
          msg = structured.sanitized_message;
        }
      } catch {
        // non-JSON error body
      }
      return { kind: "http_error", httpStatus: response.status, message: msg };
    }
    const blob = await response.blob();
    const disposition = response.headers.get("content-disposition") ?? "";
    const m = /filename="?([^";]+)"?/i.exec(disposition);
    const filename = m?.[1]?.trim() || `${reportId}.pdf`;
    return { kind: "ok", blob, filename };
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") {
      return {
        kind: "network_error",
        aborted: !linked.wasTimedOut(),
        message: linked.wasTimedOut()
          ? "Report download timed out."
          : "Report download was cancelled.",
      };
    }
    return {
      kind: "network_error",
      aborted: false,
      message: "Unable to download report PDF due to a network error.",
    };
  } finally {
    linked.cleanup();
  }
}

// ---------- Analysis Jobs ----------

export function listAuditJobs(
  auditId: string,
  options?: RequestOptions,
): Promise<B3ApiResult<AnalysisJobV3Dto[]>> {
  return requestB3({
    method: "GET",
    path: `/api/v1/audits/${encodeURIComponent(auditId)}/jobs`,
    contextLabel: "Loading analysis jobs",
    parse: parseAnalysisJobV3List,
    signal: options?.signal,
    timeoutMs: options?.timeoutMs,
  });
}

export function retryAnalysisJob(
  jobId: string,
  options?: RequestOptions,
): Promise<B3ApiResult<AnalysisJobV3Dto>> {
  return requestB3({
    method: "POST",
    path: `/api/v1/jobs/${encodeURIComponent(jobId)}/retry`,
    contextLabel: "Retrying analysis job",
    body: {},
    parse: parseAnalysisJobV3,
    signal: options?.signal,
    timeoutMs: options?.timeoutMs,
  });
}

// ---------- Helper for paginated B2 compatibility ----------

export function parseAuditHistoryPaginated<T>(
  raw: unknown,
  parser: (item: unknown) => T | null,
): PaginatedResponse<T> | null {
  return parsePaginatedResponse(raw, parser);
}
