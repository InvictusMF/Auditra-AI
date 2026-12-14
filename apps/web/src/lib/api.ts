import {
  type AssignedAudit,
  type ProposedFinding,
  type UploadedEvidence,
  parseAssignedAudit,
  parseProposedFinding,
  parseUploadedEvidence,
} from "./audit-types";
import { isTrustedEvidenceUrl } from "./evidence-validation";

export interface LivenessPayload {
  status: "live";
  service: string;
  version: string;
}

export interface ReadinessPayload {
  status: "ready" | "unavailable";
  service: string;
  database: "connected" | "unavailable";
  detail?: string | null;
}

export type EndpointCheckResult<T> =
  | {
      kind: "ok";
      httpStatus: number;
      payload: T;
      checkedAt: string;
    }
  | {
      kind: "http_error";
      httpStatus: number;
      message: string;
      detail?: string | null;
      checkedAt: string;
    }
  | {
      kind: "network_error";
      message: string;
      timedOut?: boolean;
      checkedAt: string;
    };

export type ApiResult<T> =
  | {
      kind: "ok";
      httpStatus: number;
      payload: T;
    }
  | {
      kind: "http_error";
      httpStatus: number;
      message: string;
      detail: string | null;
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
    };

export interface RequestOptions {
  signal?: AbortSignal;
  timeoutMs?: number;
  userId?: string;
}

const DEFAULT_API_BASE_URL = "http://localhost:8000";
const DEFAULT_TIMEOUT_MS = 4000;
const API_REQUEST_TIMEOUT_MS = 10000;
const UPLOAD_TIMEOUT_MS = 30000;
const EVIDENCE_FILE_TIMEOUT_MS = 15000;
const MAX_SAFE_DETAIL_LENGTH = 240;

export function getApiBaseUrl(): string {
  const configured = process.env.NEXT_PUBLIC_API_BASE_URL?.trim();
  const base = configured && configured.length > 0 ? configured : DEFAULT_API_BASE_URL;
  return base.replace(/\/+$/, "");
}

export function isLocalApiBaseUrl(baseUrl: string = getApiBaseUrl()): boolean {
  try {
    const parsed = new URL(baseUrl);
    return (
      parsed.hostname === "localhost" ||
      parsed.hostname === "127.0.0.1" ||
      parsed.hostname === "::1" ||
      parsed.hostname === "[::1]"
    );
  } catch {
    return false;
  }
}

function buildDevAuthHeaders(userId?: string): Record<string, string> {
  const trimmed = userId?.trim();
  if (!trimmed) {
    return {};
  }
  return {
    "X-Auditra-User-Id": trimmed,
  };
}

function buildApiUrl(path: string): string {
  const baseUrl = getApiBaseUrl();
  const normalizedBase = baseUrl.replace(/\/api\/v1$/, "");
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  return `${normalizedBase}${normalizedPath}`;
}

export function buildAuditPath(auditId: string): string {
  return `/api/v1/audits/${encodeURIComponent(auditId)}`;
}

export function buildEvidenceUploadPath(auditId: string, ruleId: string): string {
  return `/api/v1/audits/${encodeURIComponent(auditId)}/rules/${encodeURIComponent(ruleId)}/evidence`;
}

export function buildEvidenceFilePath(evidenceId: string): string {
  return `/api/v1/evidence/${encodeURIComponent(evidenceId)}/file`;
}

export function buildFindingPath(auditId: string, ruleId: string): string {
  return `/api/v1/audits/${encodeURIComponent(auditId)}/rules/${encodeURIComponent(ruleId)}/finding`;
}

function createLinkedAbortController(
  externalSignal: AbortSignal | undefined,
  timeoutMs: number,
): {
  signal: AbortSignal;
  wasTimedOut: () => boolean;
  cleanup: () => void;
} {
  const controller = new AbortController();
  let timedOut = false;

  const onExternalAbort = () => {
    controller.abort();
  };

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

function sanitizeDetailText(raw: string): string | null {
  const collapsed = raw.replace(/\s+/g, " ").trim();
  if (!collapsed) {
    return null;
  }
  // Never surface stack traces, filesystem paths, or raw HTML documents.
  if (
    /traceback\s*\(most recent call last\)/i.test(collapsed) ||
    /<!doctype|<html|<body/i.test(collapsed) ||
    /[A-Za-z]:\\|\/(home|Users|var|etc|srv|opt)\//.test(collapsed)
  ) {
    return null;
  }
  if (collapsed.length <= MAX_SAFE_DETAIL_LENGTH) {
    return collapsed;
  }
  return `${collapsed.slice(0, MAX_SAFE_DETAIL_LENGTH - 3).trimEnd()}...`;
}

function extractSafeErrorDetail(parsedBody: unknown): string | null {
  if (typeof parsedBody !== "object" || parsedBody === null) {
    return null;
  }

  const record = parsedBody as Record<string, unknown>;
  if (typeof record.detail === "string") {
    return sanitizeDetailText(record.detail);
  }

  // FastAPI HTTPValidationError returns detail as an array of { loc, msg, type }.
  if (Array.isArray(record.detail)) {
    const messages = record.detail
      .map((item) => {
        if (
          typeof item === "object" &&
          item !== null &&
          "msg" in item &&
          typeof (item as { msg: unknown }).msg === "string"
        ) {
          return sanitizeDetailText((item as { msg: string }).msg);
        }
        return null;
      })
      .filter((msg): msg is string => msg !== null);

    if (messages.length > 0) {
      return sanitizeDetailText(messages.join("; "));
    }
  }

  if (typeof record.message === "string") {
    return sanitizeDetailText(record.message);
  }

  return null;
}

function formatHttpErrorMessage(httpStatus: number, contextLabel: string): string {
  if (httpStatus === 400) {
    return `${contextLabel} failed: the request was invalid (HTTP 400).`;
  }
  if (httpStatus === 401 || httpStatus === 403) {
    return `${contextLabel} is not authorized (HTTP ${httpStatus}).`;
  }
  if (httpStatus === 404) {
    return `${contextLabel} could not be found (HTTP 404).`;
  }
  if (httpStatus === 413) {
    return `${contextLabel} exceeded the server size limit (HTTP 413).`;
  }
  if (httpStatus === 415) {
    return `${contextLabel} rejected an unsupported image media type (HTTP 415).`;
  }
  if (httpStatus === 422) {
    return `${contextLabel} failed backend validation (HTTP 422).`;
  }
  if (httpStatus >= 500) {
    return `${contextLabel} encountered a server error (HTTP ${httpStatus}).`;
  }
  return `${contextLabel} returned HTTP ${httpStatus}.`;
}

async function safeParseJsonBody(response: Response): Promise<{
  ok: boolean;
  body: unknown;
}> {
  const contentLength = response.headers.get("content-length");
  if (response.status === 204 || contentLength === "0") {
    return { ok: false, body: null };
  }
  try {
    const text = await response.text();
    if (!text.trim()) {
      return { ok: false, body: null };
    }
    return { ok: true, body: JSON.parse(text) as unknown };
  } catch {
    return { ok: false, body: null };
  }
}

async function fetchJsonWithTimeout<T>(
  path: string,
  timeoutMs: number = DEFAULT_TIMEOUT_MS,
): Promise<EndpointCheckResult<T>> {
  const controller = new AbortController();
  let timedOut = false;
  const timer = setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, timeoutMs);
  const url = buildApiUrl(path);
  const checkedAt = new Date().toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });

  try {
    const response = await fetch(url, {
      method: "GET",
      cache: "no-store",
      headers: {
        Accept: "application/json",
      },
      signal: controller.signal,
    });

    const parsed = await safeParseJsonBody(response);

    if (response.ok) {
      return {
        kind: "ok",
        httpStatus: response.status,
        payload: parsed.body as T,
        checkedAt,
      };
    }

    return {
      kind: "http_error",
      httpStatus: response.status,
      message: `API responded with HTTP ${response.status}.`,
      detail: extractSafeErrorDetail(parsed.body),
      checkedAt,
    };
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") {
      return {
        kind: "network_error",
        message: `Request timed out after ${timeoutMs} ms.`,
        timedOut: timedOut || true,
        checkedAt,
      };
    }
    return {
      kind: "network_error",
      message: "Unable to reach the API server.",
      timedOut: false,
      checkedAt,
    };
  } finally {
    clearTimeout(timer);
  }
}

export function fetchApiLiveness(
  timeoutMs: number = DEFAULT_TIMEOUT_MS,
): Promise<EndpointCheckResult<LivenessPayload>> {
  return fetchJsonWithTimeout<LivenessPayload>("/health/live", timeoutMs);
}

export function fetchApiReadiness(
  timeoutMs: number = DEFAULT_TIMEOUT_MS,
): Promise<EndpointCheckResult<ReadinessPayload>> {
  return fetchJsonWithTimeout<ReadinessPayload>("/health/ready", timeoutMs);
}

export async function getAudit(
  auditId: string,
  options: RequestOptions = {},
): Promise<ApiResult<AssignedAudit>> {
  const timeoutMs = options.timeoutMs ?? API_REQUEST_TIMEOUT_MS;
  const linked = createLinkedAbortController(options.signal, timeoutMs);

  try {
    const response = await fetch(buildApiUrl(buildAuditPath(auditId)), {
      method: "GET",
      cache: "no-store",
      headers: {
        Accept: "application/json",
        ...buildDevAuthHeaders(options.userId),
      },
      signal: linked.signal,
    });

    const parsed = await safeParseJsonBody(response);

    if (!response.ok) {
      return {
        kind: "http_error",
        httpStatus: response.status,
        message: formatHttpErrorMessage(response.status, "Loading audit details"),
        detail: extractSafeErrorDetail(parsed.body),
      };
    }

    if (!parsed.ok) {
      return {
        kind: "invalid_payload",
        httpStatus: response.status,
        message: "Audit endpoint returned an empty or non-JSON response.",
      };
    }

    const audit = parseAssignedAudit(parsed.body);
    if (!audit) {
      return {
        kind: "invalid_payload",
        httpStatus: response.status,
        message: "Audit response did not match the expected Batch 1 contract.",
      };
    }

    return {
      kind: "ok",
      httpStatus: response.status,
      payload: audit,
    };
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") {
      return {
        kind: "network_error",
        aborted: !linked.wasTimedOut(),
        message: linked.wasTimedOut()
          ? `Loading audit details timed out after ${timeoutMs} ms.`
          : "Audit request was superseded or cancelled.",
      };
    }
    return {
      kind: "network_error",
      aborted: false,
      message: "Unable to reach the backend API while loading audit details.",
    };
  } finally {
    linked.cleanup();
  }
}

export async function uploadEvidence(params: {
  auditId: string;
  ruleId: string;
  file: File;
  userId?: string;
  signal?: AbortSignal;
  timeoutMs?: number;
}): Promise<ApiResult<UploadedEvidence>> {
  const timeoutMs = params.timeoutMs ?? UPLOAD_TIMEOUT_MS;
  const linked = createLinkedAbortController(params.signal, timeoutMs);

  const formData = new FormData();
  formData.append("file", params.file);

  try {
    // Do not manually set Content-Type for multipart/form-data so the browser supplies the boundary.
    const response = await fetch(
      buildApiUrl(buildEvidenceUploadPath(params.auditId, params.ruleId)),
      {
        method: "POST",
        cache: "no-store",
        headers: {
          Accept: "application/json",
          ...buildDevAuthHeaders(params.userId),
        },
        body: formData,
        signal: linked.signal,
      },
    );

    const parsed = await safeParseJsonBody(response);

    if (response.status !== 201) {
      if (response.ok) {
        return {
          kind: "invalid_payload",
          httpStatus: response.status,
          message: `Expected HTTP 201 Created after uploading evidence, but received HTTP ${response.status}.`,
        };
      }
      return {
        kind: "http_error",
        httpStatus: response.status,
        message: formatHttpErrorMessage(response.status, "Uploading evidence"),
        detail: extractSafeErrorDetail(parsed.body),
      };
    }

    if (!parsed.ok) {
      return {
        kind: "invalid_payload",
        httpStatus: response.status,
        message: "Upload succeeded with HTTP 201, but the response body was empty or invalid JSON.",
      };
    }

    const uploaded = parseUploadedEvidence(parsed.body);
    if (!uploaded) {
      return {
        kind: "invalid_payload",
        httpStatus: response.status,
        message: "Upload response did not match the expected evidence contract.",
      };
    }

    if (uploaded.audit_id !== params.auditId || uploaded.rule_id !== params.ruleId) {
      return {
        kind: "invalid_payload",
        httpStatus: response.status,
        message: `Upload response identifiers (${uploaded.audit_id} / ${uploaded.rule_id}) did not match the active rule.`,
      };
    }

    const trustedUrl = isTrustedEvidenceUrl(uploaded.private_url, getApiBaseUrl());
    if (!trustedUrl.valid) {
      return {
        kind: "invalid_payload",
        httpStatus: response.status,
        message: `Upload response returned an untrusted evidence URL: ${trustedUrl.reason}`,
      };
    }

    return {
      kind: "ok",
      httpStatus: response.status,
      payload: uploaded,
    };
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") {
      return {
        kind: "network_error",
        aborted: !linked.wasTimedOut(),
        message: linked.wasTimedOut()
          ? `Evidence upload timed out after ${timeoutMs} ms. Check Auditor Review before retrying to avoid duplicate uploads.`
          : "Evidence upload was cancelled.",
      };
    }
    return {
      kind: "network_error",
      aborted: false,
      message:
        "Unable to confirm whether the upload reached the backend. Check connectivity or Auditor Review before retrying.",
    };
  } finally {
    linked.cleanup();
  }
}

export async function getEvidenceFile(params: {
  evidenceId: string;
  privateUrl?: string | null;
  userId?: string;
  signal?: AbortSignal;
  timeoutMs?: number;
}): Promise<
  ApiResult<{
    blob: Blob;
    contentType: string;
    resolvedUrl: string;
  }>
> {
  const timeoutMs = params.timeoutMs ?? EVIDENCE_FILE_TIMEOUT_MS;
  const apiBaseUrl = getApiBaseUrl();
  const targetCandidate =
    params.privateUrl && params.privateUrl.trim().length > 0
      ? params.privateUrl.trim()
      : buildEvidenceFilePath(params.evidenceId);

  const trusted = isTrustedEvidenceUrl(targetCandidate, apiBaseUrl);
  if (!trusted.valid) {
    return {
      kind: "invalid_payload",
      httpStatus: 0,
      message: trusted.reason,
    };
  }

  const linked = createLinkedAbortController(params.signal, timeoutMs);

  try {
    const response = await fetch(trusted.resolvedUrl, {
      method: "GET",
      cache: "no-store",
      headers: {
        Accept: "image/jpeg,image/png,image/webp,image/*",
        ...buildDevAuthHeaders(params.userId),
      },
      signal: linked.signal,
    });

    if (!response.ok) {
      const parsed = await safeParseJsonBody(response);
      return {
        kind: "http_error",
        httpStatus: response.status,
        message: formatHttpErrorMessage(response.status, "Retrieving private evidence photograph"),
        detail: extractSafeErrorDetail(parsed.body),
      };
    }

    const rawContentType = (response.headers.get("content-type") ?? "").toLowerCase();
    const mimeType = rawContentType.split(";")[0].trim();
    if (!mimeType.startsWith("image/")) {
      return {
        kind: "invalid_payload",
        httpStatus: response.status,
        message: "Evidence endpoint did not return an image media type.",
      };
    }

    const blob = await response.blob();
    if (blob.size <= 0) {
      return {
        kind: "invalid_payload",
        httpStatus: response.status,
        message: "Retrieved evidence photograph was empty.",
      };
    }

    return {
      kind: "ok",
      httpStatus: response.status,
      payload: {
        blob,
        contentType: mimeType,
        resolvedUrl: trusted.resolvedUrl,
      },
    };
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") {
      return {
        kind: "network_error",
        aborted: !linked.wasTimedOut(),
        message: linked.wasTimedOut()
          ? `Retrieving private evidence photograph timed out after ${timeoutMs} ms.`
          : "Evidence image request was superseded or cancelled.",
      };
    }
    return {
      kind: "network_error",
      aborted: false,
      message: "Unable to retrieve the private evidence photograph from the backend.",
    };
  } finally {
    linked.cleanup();
  }
}

export async function getFinding(params: {
  auditId: string;
  ruleId: string;
  userId?: string;
  signal?: AbortSignal;
  timeoutMs?: number;
}): Promise<ApiResult<ProposedFinding>> {
  const timeoutMs = params.timeoutMs ?? API_REQUEST_TIMEOUT_MS;
  const linked = createLinkedAbortController(params.signal, timeoutMs);

  try {
    const response = await fetch(
      buildApiUrl(buildFindingPath(params.auditId, params.ruleId)),
      {
        method: "GET",
        cache: "no-store",
        headers: {
          Accept: "application/json",
          ...buildDevAuthHeaders(params.userId),
        },
        signal: linked.signal,
      },
    );

    const parsed = await safeParseJsonBody(response);

    if (!response.ok) {
      return {
        kind: "http_error",
        httpStatus: response.status,
        message: formatHttpErrorMessage(response.status, "Checking analysis finding"),
        detail: extractSafeErrorDetail(parsed.body),
      };
    }

    if (!parsed.ok) {
      return {
        kind: "invalid_payload",
        httpStatus: response.status,
        message: "Finding endpoint returned an empty or non-JSON response.",
      };
    }

    const finding = parseProposedFinding(parsed.body);
    if (!finding) {
      return {
        kind: "invalid_payload",
        httpStatus: response.status,
        message:
          "Finding response could not be verified against the advisory analysis contract.",
      };
    }

    if (finding.audit_id !== params.auditId || finding.rule_id !== params.ruleId) {
      return {
        kind: "invalid_payload",
        httpStatus: response.status,
        message: `Finding response context (${finding.audit_id} / ${finding.rule_id}) did not match the requested rule.`,
      };
    }

    return {
      kind: "ok",
      httpStatus: response.status,
      payload: finding,
    };
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") {
      return {
        kind: "network_error",
        aborted: !linked.wasTimedOut(),
        message: linked.wasTimedOut()
          ? `Checking analysis finding timed out after ${timeoutMs} ms.`
          : "Finding request was superseded or cancelled.",
      };
    }
    return {
      kind: "network_error",
      aborted: false,
      message: "Unable to reach the backend API while checking analysis status.",
    };
  } finally {
    linked.cleanup();
  }
}
