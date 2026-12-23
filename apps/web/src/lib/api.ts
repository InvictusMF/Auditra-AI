import {
  type AssignedAudit,
  type ProposedFinding,
  type UploadedEvidence,
  parseAssignedAudit,
  parseProposedFinding,
  parseUploadedEvidence,
} from "./audit-types";
import {
  type AccountRole,
  type AccountStatus,
  type ActivationValidationDto,
  type AdminOverview,
  type AuditDetailDto,
  type AuditEventDto,
  type AuditStatus,
  type AuditSummaryDto,
  type AuthAccount,
  type AuthSessionState,
  type ChecklistDto,
  type ChecklistRuleDto,
  type ChecklistVersionDto,
  type DecisionType,
  type DraftNaRequestDto,
  type DraftSubmissionDto,
  type FinalOutcome,
  type HumanDecisionDto,
  type OutletDto,
  type OutletStatus,
  type PaginatedResponse,
  type ProposedFindingB2Dto,
  type RuleSeverity,
  type SubmissionReceiptDto,
  type UploadedEvidenceB2Dto,
  type AuditorReviewWorkspaceDto,
  parseActivationValidation,
  parseAdminOverview,
  parseAuditDetail,
  parseAuditEvent,
  parseAuditSummary,
  parseAuditorReviewWorkspace,
  parseAuthAccount,
  parseAuthSessionState,
  parseChecklist,
  parseChecklistRule,
  parseChecklistVersion,
  parseDraftSubmission,
  parseHumanDecision,
  parseOutlet,
  parsePaginatedResponse,
  parseProposedFindingB2,
  parseStructuredApiError,
  parseSubmissionReceipt,
  parseUploadedEvidenceB2,
  sanitizeDetailText,
} from "./contracts-b2";
import {
  isSupportedDisplayMediaType,
  isTrustedEvidenceUrl,
} from "./evidence-validation";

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

export type HttpErrorCategory =
  | "invalid_credentials"
  | "session_expired"
  | "csrf_error"
  | "account_inactive"
  | "forbidden"
  | "invalid_activation"
  | "conflict"
  | "validation"
  | "rate_limited"
  | "not_found"
  | "payload_too_large"
  | "unsupported_media"
  | "server_error"
  | "http_error";

export type ApiResult<T> =
  | {
      kind: "ok";
      httpStatus: number;
      payload: T;
    }
  | {
      kind: "http_error";
      httpStatus: number;
      category: HttpErrorCategory;
      code: string | null;
      message: string;
      detail: string | null;
      requestId: string | null;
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

export interface RequestOptions {
  signal?: AbortSignal;
  timeoutMs?: number;
}

export interface ApiAuthHooks {
  getCsrfToken: () => string | null;
  onSessionExpired: () => void;
  onCsrfErrorRefresh: () => Promise<void>;
}

const DEFAULT_HEALTH_TIMEOUT_MS = 4000;
const API_REQUEST_TIMEOUT_MS = 12000;
const UPLOAD_TIMEOUT_MS = 45000;
const MEDIA_FILE_TIMEOUT_MS = 20000;
const PROXY_PREFIX = "/api/proxy";

let authHooks: ApiAuthHooks | null = null;
let csrfRefreshInFlight: Promise<void> | null = null;

export function registerApiAuthHooks(hooks: ApiAuthHooks): void {
  authHooks = hooks;
}

export function clearApiAuthHooks(): void {
  authHooks = null;
  csrfRefreshInFlight = null;
}

export function getRegisteredCsrfToken(): string | null {
  return authHooks?.getCsrfToken() ?? null;
}

export function notifyRegisteredSessionExpired(): void {
  authHooks?.onSessionExpired();
}

export async function refreshRegisteredCsrfToken(): Promise<void> {
  if (!authHooks) {
    return;
  }
  if (!csrfRefreshInFlight) {
    csrfRefreshInFlight = authHooks.onCsrfErrorRefresh().finally(() => {
      csrfRefreshInFlight = null;
    });
  }
  await csrfRefreshInFlight;
}

export function getApiBaseUrl(): string {
  if (typeof window !== "undefined") {
    return `${window.location.origin}${PROXY_PREFIX}`;
  }
  return PROXY_PREFIX;
}

export function isLocalApiBaseUrl(baseUrl?: string): boolean {
  const target =
    baseUrl ??
    (typeof window !== "undefined" ? window.location.origin : "http://localhost:3000");
  try {
    const parsed = new URL(target);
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

export function buildProxyUrl(apiPath: string): string {
  const normalized = apiPath.startsWith("/") ? apiPath : `/${apiPath}`;
  if (normalized.startsWith(`${PROXY_PREFIX}/`)) {
    return normalized;
  }
  return `${PROXY_PREFIX}${normalized}`;
}

export function buildEvidenceFilePath(evidenceId: string): string {
  return `/api/v1/evidence/${encodeURIComponent(evidenceId)}/file`;
}

export function buildReferenceImageFilePath(referenceImageId: string): string {
  return `/api/v1/reference-images/${encodeURIComponent(referenceImageId)}/file`;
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

function classifyHttpError(params: {
  httpStatus: number;
  code: string | null;
  detail: string | null;
  contextLabel: string;
  isLogin?: boolean;
  isActivation?: boolean;
}): { category: HttpErrorCategory; message: string } {
  const { httpStatus, code, detail, contextLabel, isLogin, isActivation } = params;
  const upperCode = (code ?? "").toUpperCase();
  const detailLower = (detail ?? "").toLowerCase();

  if (httpStatus === 401) {
    if (isLogin) {
      return {
        category: "invalid_credentials",
        message: "Invalid email or password. Check your credentials and try again.",
      };
    }
    return {
      category: "session_expired",
      message: "Your session has expired. Sign in again to continue.",
    };
  }

  if (httpStatus === 403) {
    if (upperCode.includes("CSRF") || detailLower.includes("csrf")) {
      return {
        category: "csrf_error",
        message:
          "Security verification token expired or mismatched. Your session token has been refreshed — review your input and try again.",
      };
    }
    if (
      upperCode.includes("DISABLED") ||
      upperCode.includes("PENDING") ||
      detailLower.includes("disabled") ||
      detailLower.includes("pending activation")
    ) {
      return {
        category: "account_inactive",
        message:
          detail ??
          "This account is not active. Contact an administrator for assistance.",
      };
    }
    return {
      category: "forbidden",
      message: `${contextLabel} is not permitted for your account (HTTP 403).`,
    };
  }

  if (isActivation && (httpStatus === 400 || httpStatus === 410)) {
    return {
      category: "invalid_activation",
      message:
        detail ??
        "This activation link is invalid, already used, or expired. Ask an administrator to issue a new activation link.",
    };
  }

  if (httpStatus === 404) {
    return {
      category: "not_found",
      message: `${contextLabel} could not be found (HTTP 404).`,
    };
  }
  if (httpStatus === 409) {
    return {
      category: "conflict",
      message:
        detail ??
        `${contextLabel} could not be completed because of a state conflict (HTTP 409).`,
    };
  }
  if (httpStatus === 410) {
    return {
      category: "invalid_activation",
      message: detail ?? "This resource has expired or is no longer available (HTTP 410).",
    };
  }
  if (httpStatus === 413) {
    return {
      category: "payload_too_large",
      message: `${contextLabel} exceeded the 10 MiB server size limit (HTTP 413).`,
    };
  }
  if (httpStatus === 415) {
    return {
      category: "unsupported_media",
      message: `${contextLabel} rejected an unsupported file format (HTTP 415).`,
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
        detail ??
        "Too many requests in a short period. Wait briefly before trying again.",
    };
  }
  if (httpStatus >= 500) {
    return {
      category: "server_error",
      message: `${contextLabel} encountered a server error (HTTP ${httpStatus}).`,
    };
  }
  return {
    category: "http_error",
    message: `${contextLabel} returned HTTP ${httpStatus}.`,
  };
}

async function requestJson<T>(params: {
  method: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  path: string;
  contextLabel: string;
  parse: (raw: unknown) => T | null;
  body?: unknown;
  options?: RequestOptions;
  isPublicAuth?: boolean;
  isLogin?: boolean;
  isActivation?: boolean;
  suppressSessionExpiryHook?: boolean;
  expectedStatuses?: number[];
}): Promise<ApiResult<T>> {
  const timeoutMs = params.options?.timeoutMs ?? API_REQUEST_TIMEOUT_MS;
  const linked = createLinkedAbortController(params.options?.signal, timeoutMs);
  const isMutation = params.method !== "GET";

  const headers: Record<string, string> = {
    Accept: "application/json",
  };

  let requestBody: BodyInit | undefined;
  if (params.body instanceof FormData) {
    requestBody = params.body;
  } else if (params.body !== undefined) {
    headers["Content-Type"] = "application/json";
    requestBody = JSON.stringify(params.body);
  }

  if (isMutation && !params.isPublicAuth) {
    const csrf = authHooks?.getCsrfToken();
    if (csrf) {
      headers["X-CSRF-Token"] = csrf;
    }
  }

  try {
    const response = await fetch(buildProxyUrl(params.path), {
      method: params.method,
      credentials: "include",
      cache: "no-store",
      headers,
      body: requestBody,
      signal: linked.signal,
    });

    if (response.status === 204) {
      const parsed204 = params.parse(null);
      if (parsed204 === null && !params.expectedStatuses?.includes(204)) {
        return {
          kind: "invalid_payload",
          httpStatus: 204,
          message: `${params.contextLabel} returned an unexpected empty 204 response.`,
        };
      }
      return {
        kind: "ok",
        httpStatus: 204,
        payload: parsed204 as T,
      };
    }

    const parsedBody = await safeParseJsonBody(response);

    const statusOk = params.expectedStatuses
      ? params.expectedStatuses.includes(response.status)
      : response.ok;

    if (!statusOk) {
      if (response.ok && params.expectedStatuses) {
        return {
          kind: "invalid_payload",
          httpStatus: response.status,
          message: `Expected HTTP ${params.expectedStatuses.join("/")} for ${params.contextLabel}, received HTTP ${response.status}.`,
        };
      }

      const structured = parsedBody.ok
        ? parseStructuredApiError(parsedBody.body)
        : null;
      const classified = classifyHttpError({
        httpStatus: response.status,
        code: structured?.code ?? null,
        detail: structured?.sanitized_message ?? null,
        contextLabel: params.contextLabel,
        isLogin: params.isLogin,
        isActivation: params.isActivation,
      });

      if (
        classified.category === "session_expired" &&
        !params.suppressSessionExpiryHook
      ) {
        authHooks?.onSessionExpired();
      } else if (classified.category === "csrf_error" && authHooks) {
        if (!csrfRefreshInFlight) {
          csrfRefreshInFlight = authHooks.onCsrfErrorRefresh().finally(() => {
            csrfRefreshInFlight = null;
          });
        }
        await csrfRefreshInFlight;
      }

      return {
        kind: "http_error",
        httpStatus: response.status,
        category: classified.category,
        code: structured?.code ?? null,
        message: classified.message,
        detail: structured?.sanitized_message ?? null,
        requestId: structured?.request_id ?? null,
      };
    }

    if (!parsedBody.ok) {
      return {
        kind: "invalid_payload",
        httpStatus: response.status,
        message: `${params.contextLabel} returned an empty or non-JSON response.`,
      };
    }

    const validated = params.parse(parsedBody.body);
    if (validated === null) {
      return {
        kind: "invalid_payload",
        httpStatus: response.status,
        message: `${params.contextLabel} returned data that did not match the expected contract.`,
      };
    }

    return {
      kind: "ok",
      httpStatus: response.status,
      payload: validated,
    };
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") {
      return {
        kind: "network_error",
        aborted: !linked.wasTimedOut(),
        timedOut: linked.wasTimedOut(),
        message: linked.wasTimedOut()
          ? `${params.contextLabel} timed out after ${timeoutMs} ms.`
          : `${params.contextLabel} was cancelled.`,
      };
    }
    return {
      kind: "network_error",
      aborted: false,
      timedOut: false,
      message: `Unable to reach the server while ${params.contextLabel.toLowerCase()}.`,
    };
  } finally {
    linked.cleanup();
  }
}

// ---------- Health Checks (Public /status) ----------

async function fetchJsonHealth<T>(
  path: string,
  timeoutMs: number = DEFAULT_HEALTH_TIMEOUT_MS,
): Promise<EndpointCheckResult<T>> {
  const controller = new AbortController();
  let timedOut = false;
  const timer = setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, timeoutMs);

  const checkedAt = new Date().toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });

  try {
    const response = await fetch(buildProxyUrl(path), {
      method: "GET",
      cache: "no-store",
      headers: { Accept: "application/json" },
      signal: controller.signal,
    });
    const parsed = await safeParseJsonBody(response);

    if (response.ok && parsed.ok) {
      return {
        kind: "ok",
        httpStatus: response.status,
        payload: parsed.body as T,
        checkedAt,
      };
    }

    const err = parsed.ok ? parseStructuredApiError(parsed.body) : null;
    return {
      kind: "http_error",
      httpStatus: response.status,
      message: `API responded with HTTP ${response.status}.`,
      detail: err?.sanitized_message ?? null,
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
  timeoutMs: number = DEFAULT_HEALTH_TIMEOUT_MS,
): Promise<EndpointCheckResult<LivenessPayload>> {
  return fetchJsonHealth<LivenessPayload>("/health/live", timeoutMs);
}

export function fetchApiReadiness(
  timeoutMs: number = DEFAULT_HEALTH_TIMEOUT_MS,
): Promise<EndpointCheckResult<ReadinessPayload>> {
  return fetchJsonHealth<ReadinessPayload>("/health/ready", timeoutMs);
}

// ---------- Authentication ----------

export function fetchAuthMe(
  options?: RequestOptions,
): Promise<ApiResult<AuthSessionState>> {
  return requestJson({
    method: "GET",
    path: "/api/v1/auth/me",
    contextLabel: "Restoring session",
    parse: parseAuthSessionState,
    suppressSessionExpiryHook: true,
    options,
  });
}

export function loginWithCredentials(
  email: string,
  password: string,
  options?: RequestOptions,
): Promise<ApiResult<AuthSessionState>> {
  return requestJson({
    method: "POST",
    path: "/api/v1/auth/login",
    contextLabel: "Signing in",
    body: { email: email.trim().toLowerCase(), password },
    parse: parseAuthSessionState,
    isPublicAuth: true,
    isLogin: true,
    suppressSessionExpiryHook: true,
    options,
  });
}

export function logoutSession(
  options?: RequestOptions,
): Promise<ApiResult<null>> {
  return requestJson({
    method: "POST",
    path: "/api/v1/auth/logout",
    contextLabel: "Signing out",
    parse: () => null,
    expectedStatuses: [204],
    suppressSessionExpiryHook: true,
    options,
  });
}

export function validateActivationToken(
  token: string,
  options?: RequestOptions,
): Promise<ApiResult<ActivationValidationDto>> {
  return requestJson({
    method: "GET",
    path: `/api/v1/auth/activate/validate?token=${encodeURIComponent(token)}`,
    contextLabel: "Validating activation token",
    parse: parseActivationValidation,
    isActivation: true,
    suppressSessionExpiryHook: true,
    options,
  });
}

export function completeAccountActivation(
  token: string,
  password: string,
  options?: RequestOptions,
): Promise<ApiResult<{ activated: true }>> {
  return requestJson({
    method: "POST",
    path: "/api/v1/auth/activate",
    contextLabel: "Activating account",
    body: { token, password },
    parse: (raw) => {
      if (
        typeof raw === "object" &&
        raw !== null &&
        (raw as { activated?: unknown }).activated === true
      ) {
        return { activated: true as const };
      }
      return null;
    },
    isPublicAuth: true,
    isActivation: true,
    suppressSessionExpiryHook: true,
    options,
  });
}

export function changeAccountPassword(
  currentPassword: string,
  newPassword: string,
  options?: RequestOptions,
): Promise<ApiResult<AuthSessionState>> {
  return requestJson({
    method: "POST",
    path: "/api/v1/auth/change-password",
    contextLabel: "Updating password",
    body: { current_password: currentPassword, new_password: newPassword },
    parse: parseAuthSessionState,
    options,
  });
}

// ---------- Admin Overview & Accounts ----------

export function getAdminOverview(
  options?: RequestOptions,
): Promise<ApiResult<AdminOverview>> {
  return requestJson({
    method: "GET",
    path: "/api/v1/admin/overview",
    contextLabel: "Loading admin overview",
    parse: parseAdminOverview,
    options,
  });
}

function buildQueryString(params: Record<string, string | number | boolean | undefined | null>): string {
  const sp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && String(v).trim() !== "") {
      sp.set(k, String(v));
    }
  }
  const str = sp.toString();
  return str ? `?${str}` : "";
}

export function listAdminAccounts(
  query: {
    page?: number;
    page_size?: number;
    search?: string;
    role?: AccountRole | "";
    status?: AccountStatus | "";
  } = {},
  options?: RequestOptions,
): Promise<ApiResult<PaginatedResponse<AuthAccount>>> {
  const qs = buildQueryString(query);
  return requestJson({
    method: "GET",
    path: `/api/v1/admin/accounts${qs}`,
    contextLabel: "Loading accounts",
    parse: (raw) => parsePaginatedResponse(raw, parseAuthAccount),
    options,
  });
}

export interface ProvisionedAccountResult {
  account: AuthAccount;
  activation_url: string;
}

function parseProvisionedAccount(raw: unknown): ProvisionedAccountResult | null {
  if (typeof raw !== "object" || raw === null) {
    return null;
  }
  const rec = raw as Record<string, unknown>;
  const account = parseAuthAccount(rec.account);
  const activationUrl =
    typeof rec.activation_url === "string" && rec.activation_url.trim().length > 0
      ? rec.activation_url.trim()
      : null;
  if (!account || !activationUrl) {
    return null;
  }
  return { account, activation_url: activationUrl };
}

export function createAdminAccount(
  payload: {
    email: string;
    full_name: string;
    role: AccountRole;
    outlet_id?: string | null;
  },
  options?: RequestOptions,
): Promise<ApiResult<ProvisionedAccountResult>> {
  const body: Record<string, unknown> = {
    email: payload.email.trim().toLowerCase(),
    full_name: payload.full_name.trim(),
    role: payload.role,
  };
  if (payload.role === "DEALER" && payload.outlet_id) {
    body.outlet_id = payload.outlet_id;
  }
  return requestJson({
    method: "POST",
    path: "/api/v1/admin/accounts",
    contextLabel: "Provisioning account",
    body,
    parse: parseProvisionedAccount,
    expectedStatuses: [201],
    options,
  });
}

export function updateAdminAccount(
  userId: string,
  payload: { full_name?: string; outlet_id?: string | null },
  options?: RequestOptions,
): Promise<ApiResult<AuthAccount>> {
  return requestJson({
    method: "PATCH",
    path: `/api/v1/admin/accounts/${encodeURIComponent(userId)}`,
    contextLabel: "Updating account",
    body: payload,
    parse: parseAuthAccount,
    options,
  });
}

export function setAdminAccountEnabled(
  userId: string,
  action: "enable" | "disable",
  options?: RequestOptions,
): Promise<ApiResult<AuthAccount>> {
  return requestJson({
    method: "POST",
    path: `/api/v1/admin/accounts/${encodeURIComponent(userId)}/${action}`,
    contextLabel: action === "disable" ? "Disabling account" : "Enabling account",
    body: {},
    parse: parseAuthAccount,
    options,
  });
}

export function reissueAccountActivation(
  userId: string,
  options?: RequestOptions,
): Promise<ApiResult<{ activation_url: string; expires_at?: string | null }>> {
  return requestJson({
    method: "POST",
    path: `/api/v1/admin/accounts/${encodeURIComponent(userId)}/reissue-activation`,
    contextLabel: "Reissuing activation link",
    body: {},
    parse: (raw) => {
      if (typeof raw !== "object" || raw === null) {
        return null;
      }
      const rec = raw as Record<string, unknown>;
      if (typeof rec.activation_url !== "string" || !rec.activation_url.trim()) {
        return null;
      }
      return {
        activation_url: rec.activation_url.trim(),
        expires_at: typeof rec.expires_at === "string" ? rec.expires_at : null,
      };
    },
    options,
  });
}

// ---------- Admin Outlets ----------

export function listAdminOutlets(
  query: {
    page?: number;
    page_size?: number;
    search?: string;
    status?: OutletStatus | "";
    region?: string;
  } = {},
  options?: RequestOptions,
): Promise<ApiResult<PaginatedResponse<OutletDto>>> {
  const qs = buildQueryString(query);
  return requestJson({
    method: "GET",
    path: `/api/v1/admin/outlets${qs}`,
    contextLabel: "Loading outlets",
    parse: (raw) => parsePaginatedResponse(raw, parseOutlet),
    options,
  });
}

export function getAdminOutlet(
  outletId: string,
  options?: RequestOptions,
): Promise<ApiResult<OutletDto>> {
  return requestJson({
    method: "GET",
    path: `/api/v1/admin/outlets/${encodeURIComponent(outletId)}`,
    contextLabel: "Loading outlet details",
    parse: parseOutlet,
    options,
  });
}

export function createAdminOutlet(
  payload: {
    code: string;
    name: string;
    city?: string | null;
    region?: string | null;
    assigned_dealer_user_id?: string | null;
  },
  options?: RequestOptions,
): Promise<ApiResult<OutletDto>> {
  return requestJson({
    method: "POST",
    path: "/api/v1/admin/outlets",
    contextLabel: "Creating outlet",
    body: {
      code: payload.code.trim().toUpperCase(),
      name: payload.name.trim(),
      city: payload.city?.trim() || null,
      region: payload.region?.trim() || null,
      assigned_dealer_user_id: payload.assigned_dealer_user_id || null,
    },
    parse: parseOutlet,
    expectedStatuses: [201],
    options,
  });
}

export function updateAdminOutlet(
  outletId: string,
  payload: {
    code?: string;
    name?: string;
    city?: string | null;
    region?: string | null;
    assigned_dealer_user_id?: string | null;
  },
  options?: RequestOptions,
): Promise<ApiResult<OutletDto>> {
  return requestJson({
    method: "PATCH",
    path: `/api/v1/admin/outlets/${encodeURIComponent(outletId)}`,
    contextLabel: "Updating outlet",
    body: {
      ...payload,
      code: payload.code ? payload.code.trim().toUpperCase() : undefined,
      name: payload.name ? payload.name.trim() : undefined,
    },
    parse: parseOutlet,
    options,
  });
}

export function archiveAdminOutlet(
  outletId: string,
  reason?: string,
  options?: RequestOptions,
): Promise<ApiResult<OutletDto>> {
  return requestJson({
    method: "POST",
    path: `/api/v1/admin/outlets/${encodeURIComponent(outletId)}/archive`,
    contextLabel: "Archiving outlet",
    body: reason?.trim() ? { reason: reason.trim() } : {},
    parse: parseOutlet,
    options,
  });
}

// ---------- Admin Checklists & Reference Images ----------

export function listAdminChecklists(
  query: { page?: number; page_size?: number; search?: string } = {},
  options?: RequestOptions,
): Promise<ApiResult<PaginatedResponse<ChecklistDto>>> {
  const qs = buildQueryString(query);
  return requestJson({
    method: "GET",
    path: `/api/v1/admin/checklists${qs}`,
    contextLabel: "Loading checklists",
    parse: (raw) => parsePaginatedResponse(raw, parseChecklist),
    options,
  });
}

export function getAdminChecklistVersion(
  checklistId: string,
  version: string,
  options?: RequestOptions,
): Promise<ApiResult<ChecklistVersionDto>> {
  return requestJson({
    method: "GET",
    path: `/api/v1/admin/checklists/${encodeURIComponent(checklistId)}/versions/${encodeURIComponent(version)}`,
    contextLabel: "Loading checklist version",
    parse: parseChecklistVersion,
    options,
  });
}

export function createAdminChecklistDraft(
  payload: {
    checklist_id?: string;
    version: string;
    title: string;
    description?: string | null;
  },
  options?: RequestOptions,
): Promise<ApiResult<ChecklistVersionDto>> {
  return requestJson({
    method: "POST",
    path: "/api/v1/admin/checklists",
    contextLabel: "Creating checklist draft",
    body: {
      checklist_id: payload.checklist_id?.trim() || undefined,
      version: payload.version.trim(),
      title: payload.title.trim(),
      description: payload.description?.trim() || null,
    },
    parse: parseChecklistVersion,
    expectedStatuses: [201],
    options,
  });
}

export function updateAdminChecklistDraft(
  checklistId: string,
  version: string,
  payload: { title: string; description?: string | null },
  options?: RequestOptions,
): Promise<ApiResult<ChecklistVersionDto>> {
  return requestJson({
    method: "PATCH",
    path: `/api/v1/admin/checklists/${encodeURIComponent(checklistId)}/versions/${encodeURIComponent(version)}`,
    contextLabel: "Updating checklist metadata",
    body: {
      title: payload.title.trim(),
      description: payload.description?.trim() || null,
    },
    parse: parseChecklistVersion,
    options,
  });
}

export interface UpsertChecklistRuleInput {
  rule_id: string;
  title: string;
  category: string;
  criterion: string;
  required_view: string;
  weight: number;
  severity: RuleSeverity;
  na_eligible: boolean;
  reference_image_required: boolean;
  display_order: number;
}

export function addChecklistDraftRule(
  checklistId: string,
  version: string,
  rule: UpsertChecklistRuleInput,
  options?: RequestOptions,
): Promise<ApiResult<ChecklistRuleDto>> {
  return requestJson({
    method: "POST",
    path: `/api/v1/admin/checklists/${encodeURIComponent(checklistId)}/versions/${encodeURIComponent(version)}/rules`,
    contextLabel: "Adding checklist rule",
    body: rule,
    parse: parseChecklistRule,
    expectedStatuses: [201],
    options,
  });
}

export function updateChecklistDraftRule(
  checklistId: string,
  version: string,
  ruleId: string,
  rule: Partial<UpsertChecklistRuleInput>,
  options?: RequestOptions,
): Promise<ApiResult<ChecklistRuleDto>> {
  return requestJson({
    method: "PATCH",
    path: `/api/v1/admin/checklists/${encodeURIComponent(checklistId)}/versions/${encodeURIComponent(version)}/rules/${encodeURIComponent(ruleId)}`,
    contextLabel: "Updating checklist rule",
    body: rule,
    parse: parseChecklistRule,
    options,
  });
}

export function deleteChecklistDraftRule(
  checklistId: string,
  version: string,
  ruleId: string,
  options?: RequestOptions,
): Promise<ApiResult<null>> {
  return requestJson({
    method: "DELETE",
    path: `/api/v1/admin/checklists/${encodeURIComponent(checklistId)}/versions/${encodeURIComponent(version)}/rules/${encodeURIComponent(ruleId)}`,
    contextLabel: "Removing checklist rule",
    parse: () => null,
    expectedStatuses: [204],
    options,
  });
}

export function uploadRuleReferenceImage(params: {
  checklistId: string;
  version: string;
  ruleId: string;
  file: File;
  signal?: AbortSignal;
}): Promise<ApiResult<{ reference_image_id: string }>> {
  const formData = new FormData();
  formData.append("file", params.file);
  return requestJson({
    method: "POST",
    path: `/api/v1/admin/checklists/${encodeURIComponent(params.checklistId)}/versions/${encodeURIComponent(params.version)}/rules/${encodeURIComponent(params.ruleId)}/reference-image`,
    contextLabel: "Uploading reference image",
    body: formData,
    parse: (raw) => {
      if (typeof raw !== "object" || raw === null) {
        return null;
      }
      const refId = (raw as { reference_image_id?: unknown }).reference_image_id;
      if (typeof refId !== "string" || !refId.trim()) {
        return null;
      }
      return { reference_image_id: refId.trim() };
    },
    expectedStatuses: [200, 201],
    options: { signal: params.signal, timeoutMs: UPLOAD_TIMEOUT_MS },
  });
}

export function publishChecklistVersion(
  checklistId: string,
  version: string,
  options?: RequestOptions,
): Promise<ApiResult<ChecklistVersionDto>> {
  return requestJson({
    method: "POST",
    path: `/api/v1/admin/checklists/${encodeURIComponent(checklistId)}/versions/${encodeURIComponent(version)}/publish`,
    contextLabel: "Publishing checklist version",
    body: {},
    parse: parseChecklistVersion,
    options,
  });
}

export function cloneChecklistVersion(
  checklistId: string,
  version: string,
  newVersion: string,
  options?: RequestOptions,
): Promise<ApiResult<ChecklistVersionDto>> {
  return requestJson({
    method: "POST",
    path: `/api/v1/admin/checklists/${encodeURIComponent(checklistId)}/versions/${encodeURIComponent(version)}/clone`,
    contextLabel: "Cloning checklist version",
    body: { new_version: newVersion.trim() },
    parse: parseChecklistVersion,
    expectedStatuses: [201],
    options,
  });
}

// ---------- Audits (Shared Role-Scoped & Admin Management) ----------

export function listAudits(
  query: {
    page?: number;
    page_size?: number;
    status?: AuditStatus | "";
    outlet_id?: string;
    auditor_id?: string;
    overdue_only?: boolean;
    due_after?: string;
    due_before?: string;
    search?: string;
  } = {},
  options?: RequestOptions,
): Promise<ApiResult<PaginatedResponse<AuditSummaryDto>>> {
  const qs = buildQueryString(query);
  return requestJson({
    method: "GET",
    path: `/api/v1/audits${qs}`,
    contextLabel: "Loading audits",
    parse: (raw) => parsePaginatedResponse(raw, parseAuditSummary),
    options,
  });
}

export function createAuditAssignment(
  payload: {
    outlet_id: string;
    checklist_id: string;
    checklist_version: string;
    assigned_auditor_user_id: string;
    due_at: string;
  },
  options?: RequestOptions,
): Promise<ApiResult<AuditDetailDto>> {
  return requestJson({
    method: "POST",
    path: "/api/v1/audits",
    contextLabel: "Assigning audit",
    body: payload,
    parse: parseAuditDetail,
    expectedStatuses: [201],
    options,
  });
}

export function getAuditDetail(
  auditId: string,
  options?: RequestOptions,
): Promise<ApiResult<AuditDetailDto>> {
  return requestJson({
    method: "GET",
    path: `/api/v1/audits/${encodeURIComponent(auditId)}`,
    contextLabel: "Loading audit details",
    parse: parseAuditDetail,
    options,
  });
}

export function getAuditHistory(
  auditId: string,
  options?: RequestOptions,
): Promise<ApiResult<{ events: AuditEventDto[] }>> {
  return requestJson({
    method: "GET",
    path: `/api/v1/audits/${encodeURIComponent(auditId)}/history`,
    contextLabel: "Loading audit history",
    parse: (raw) => {
      if (typeof raw !== "object" || raw === null) {
        return null;
      }
      const eventsRaw = (raw as { events?: unknown }).events;
      if (!Array.isArray(eventsRaw)) {
        return null;
      }
      const events = eventsRaw
        .map(parseAuditEvent)
        .filter((e): e is AuditEventDto => e !== null);
      return { events };
    },
    options,
  });
}

export function reviseAuditDeadline(
  auditId: string,
  payload: { due_at: string; reason: string },
  options?: RequestOptions,
): Promise<ApiResult<AuditDetailDto>> {
  return requestJson({
    method: "PATCH",
    path: `/api/v1/audits/${encodeURIComponent(auditId)}/deadline`,
    contextLabel: "Revising audit deadline",
    body: { due_at: payload.due_at, reason: payload.reason.trim() },
    parse: parseAuditDetail,
    options,
  });
}

export function reassignAuditAuditor(
  auditId: string,
  payload: { assigned_auditor_user_id: string; reason: string },
  options?: RequestOptions,
): Promise<ApiResult<AuditDetailDto>> {
  return requestJson({
    method: "POST",
    path: `/api/v1/audits/${encodeURIComponent(auditId)}/reassign-auditor`,
    contextLabel: "Reassigning auditor",
    body: {
      assigned_auditor_user_id: payload.assigned_auditor_user_id,
      reason: payload.reason.trim(),
    },
    parse: parseAuditDetail,
    options,
  });
}

// ---------- Dealer Draft, Evidence Upload, and Submission ----------

export function getDealerDraft(
  auditId: string,
  options?: RequestOptions,
): Promise<ApiResult<DraftSubmissionDto>> {
  return requestJson({
    method: "GET",
    path: `/api/v1/audits/${encodeURIComponent(auditId)}/draft`,
    contextLabel: "Loading saved draft",
    parse: parseDraftSubmission,
    options,
  });
}

export function saveDealerDraft(
  auditId: string,
  payload: {
    rule_evidence_map: Record<string, string[]>;
    na_requests: DraftNaRequestDto[];
  },
  options?: RequestOptions,
): Promise<ApiResult<DraftSubmissionDto>> {
  return requestJson({
    method: "PUT",
    path: `/api/v1/audits/${encodeURIComponent(auditId)}/draft`,
    contextLabel: "Saving draft",
    body: payload,
    parse: parseDraftSubmission,
    options,
  });
}

export function uploadDealerEvidenceB2(params: {
  auditId: string;
  ruleId: string;
  file: File;
  replaceEvidenceId?: string | null;
  signal?: AbortSignal;
  timeoutMs?: number;
}): Promise<ApiResult<UploadedEvidenceB2Dto>> {
  const formData = new FormData();
  formData.append("file", params.file);
  formData.append("rule_id", params.ruleId);
  if (params.replaceEvidenceId) {
    formData.append("replace_evidence_id", params.replaceEvidenceId);
  }

  return requestJson({
    method: "POST",
    path: `/api/v1/audits/${encodeURIComponent(params.auditId)}/evidence`,
    contextLabel: "Uploading evidence photograph",
    body: formData,
    parse: parseUploadedEvidenceB2,
    expectedStatuses: [201],
    options: {
      signal: params.signal,
      timeoutMs: params.timeoutMs ?? UPLOAD_TIMEOUT_MS,
    },
  });
}

export function submitDealerAudit(
  auditId: string,
  payload: {
    idempotency_key: string;
    submission_type: "initial" | "retake";
  },
  options?: RequestOptions,
): Promise<ApiResult<SubmissionReceiptDto>> {
  return requestJson({
    method: "POST",
    path: `/api/v1/audits/${encodeURIComponent(auditId)}/submissions`,
    contextLabel: "Submitting audit",
    body: payload,
    parse: parseSubmissionReceipt,
    expectedStatuses: [202, 201, 200],
    options,
  });
}

// ---------- Auditor Review & Human Decisions ----------

export function getAuditorReviewWorkspace(
  auditId: string,
  options?: RequestOptions,
): Promise<ApiResult<AuditorReviewWorkspaceDto>> {
  return requestJson({
    method: "GET",
    path: `/api/v1/audits/${encodeURIComponent(auditId)}/review`,
    contextLabel: "Loading review workspace",
    parse: parseAuditorReviewWorkspace,
    options,
  });
}

export function getRuleFindingB2(
  auditId: string,
  ruleId: string,
  options?: RequestOptions,
): Promise<ApiResult<ProposedFindingB2Dto>> {
  return requestJson({
    method: "GET",
    path: `/api/v1/audits/${encodeURIComponent(auditId)}/rules/${encodeURIComponent(ruleId)}/finding`,
    contextLabel: "Checking advisory AI finding",
    parse: parseProposedFindingB2,
    options,
  });
}

export function submitHumanRuleDecision(
  auditId: string,
  ruleId: string,
  payload: {
    decision_type: DecisionType;
    final_outcome: FinalOutcome | null;
    reason: string;
    linked_evidence_ids: string[];
    retake_due_at?: string | null;
  },
  options?: RequestOptions,
): Promise<ApiResult<HumanDecisionDto>> {
  return requestJson({
    method: "POST",
    path: `/api/v1/audits/${encodeURIComponent(auditId)}/rules/${encodeURIComponent(ruleId)}/decision`,
    contextLabel: "Recording rule decision",
    body: {
      ...payload,
      reason: payload.reason.trim(),
    },
    parse: parseHumanDecision,
    options,
  });
}

export function completeAuditReview(
  auditId: string,
  summaryNote?: string,
  options?: RequestOptions,
): Promise<ApiResult<{ status: AuditStatus }>> {
  return requestJson({
    method: "POST",
    path: `/api/v1/audits/${encodeURIComponent(auditId)}/complete-review`,
    contextLabel: "Completing audit review",
    body: summaryNote?.trim() ? { summary_note: summaryNote.trim() } : {},
    parse: (raw) => {
      if (
        typeof raw === "object" &&
        raw !== null &&
        (raw as { status?: unknown }).status === "review_completed"
      ) {
        return { status: "review_completed" as const };
      }
      return null;
    },
    options,
  });
}

// ---------- Private Binary Media (Evidence & Reference Images) ----------

export async function getPrivateMediaFile(params: {
  kind: "evidence" | "reference";
  id: string;
  privateUrl?: string | null;
  signal?: AbortSignal;
  timeoutMs?: number;
}): Promise<
  ApiResult<{
    blob: Blob;
    contentType: string;
    resolvedUrl: string;
  }>
> {
  const timeoutMs = params.timeoutMs ?? MEDIA_FILE_TIMEOUT_MS;
  const fallbackPath =
    params.kind === "evidence"
      ? buildEvidenceFilePath(params.id)
      : buildReferenceImageFilePath(params.id);
  const candidate =
    params.privateUrl && params.privateUrl.trim().length > 0
      ? params.privateUrl.trim()
      : fallbackPath;

  const trusted = isTrustedEvidenceUrl(candidate);
  if (!trusted.valid) {
    return {
      kind: "invalid_payload",
      httpStatus: 0,
      message: trusted.reason,
    };
  }

  // Extract relative proxy path so tests and browser both fetch cleanly.
  const urlObj = new URL(trusted.resolvedUrl);
  const targetUrl = `${urlObj.pathname}${urlObj.search}`;

  const linked = createLinkedAbortController(params.signal, timeoutMs);

  try {
    const response = await fetch(targetUrl, {
      method: "GET",
      credentials: "include",
      cache: "no-store",
      headers: {
        Accept: "image/jpeg,image/png,image/webp,image/*",
      },
      signal: linked.signal,
    });

    if (!response.ok) {
      const parsed = await safeParseJsonBody(response);
      const structured = parsed.ok ? parseStructuredApiError(parsed.body) : null;
      const classified = classifyHttpError({
        httpStatus: response.status,
        code: structured?.code ?? null,
        detail: structured?.sanitized_message ?? null,
        contextLabel:
          params.kind === "evidence"
            ? "Retrieving private evidence photograph"
            : "Retrieving reference image",
      });
      if (classified.category === "session_expired") {
        authHooks?.onSessionExpired();
      }
      return {
        kind: "http_error",
        httpStatus: response.status,
        category: classified.category,
        code: structured?.code ?? null,
        message: classified.message,
        detail: structured?.sanitized_message ?? null,
        requestId: structured?.request_id ?? null,
      };
    }

    const rawContentType = (response.headers.get("content-type") ?? "").toLowerCase();
    const mimeType = rawContentType.split(";")[0].trim();
    if (!isSupportedDisplayMediaType(mimeType)) {
      return {
        kind: "invalid_payload",
        httpStatus: response.status,
        message: "Media endpoint did not return a supported image format.",
      };
    }

    const blob = await response.blob();
    if (blob.size <= 0) {
      return {
        kind: "invalid_payload",
        httpStatus: response.status,
        message: "Retrieved image was empty.",
      };
    }

    return {
      kind: "ok",
      httpStatus: response.status,
      payload: {
        blob,
        contentType: mimeType,
        resolvedUrl: targetUrl,
      },
    };
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") {
      return {
        kind: "network_error",
        aborted: !linked.wasTimedOut(),
        timedOut: linked.wasTimedOut(),
        message: linked.wasTimedOut()
          ? `Retrieving private image timed out after ${timeoutMs} ms.`
          : "Image request was superseded or cancelled.",
      };
    }
    return {
      kind: "network_error",
      aborted: false,
      timedOut: false,
      message: "Unable to retrieve the private image from the server.",
    };
  } finally {
    linked.cleanup();
  }
}

// ---------- Batch 1 compatibility wrappers (without dev headers; removed once screens migrate) ----------

export function getAudit(
  auditId: string,
  options: RequestOptions = {},
): Promise<ApiResult<AssignedAudit>> {
  return requestJson({
    method: "GET",
    path: `/api/v1/audits/${encodeURIComponent(auditId)}`,
    contextLabel: "Loading audit details",
    parse: parseAssignedAudit,
    options,
  });
}

export function uploadEvidence(params: {
  auditId: string;
  ruleId: string;
  file: File;
  signal?: AbortSignal;
  timeoutMs?: number;
}): Promise<ApiResult<UploadedEvidence>> {
  const formData = new FormData();
  formData.append("file", params.file);
  return requestJson({
    method: "POST",
    path: `/api/v1/audits/${encodeURIComponent(params.auditId)}/rules/${encodeURIComponent(params.ruleId)}/evidence`,
    contextLabel: "Uploading evidence",
    body: formData,
    parse: parseUploadedEvidence,
    expectedStatuses: [201],
    options: {
      signal: params.signal,
      timeoutMs: params.timeoutMs ?? UPLOAD_TIMEOUT_MS,
    },
  });
}

export function getEvidenceFile(params: {
  evidenceId: string;
  privateUrl?: string | null;
  signal?: AbortSignal;
  timeoutMs?: number;
}) {
  return getPrivateMediaFile({
    kind: "evidence",
    id: params.evidenceId,
    privateUrl: params.privateUrl,
    signal: params.signal,
    timeoutMs: params.timeoutMs,
  });
}

export function getFinding(params: {
  auditId: string;
  ruleId: string;
  signal?: AbortSignal;
  timeoutMs?: number;
}): Promise<ApiResult<ProposedFinding>> {
  return requestJson({
    method: "GET",
    path: `/api/v1/audits/${encodeURIComponent(params.auditId)}/rules/${encodeURIComponent(params.ruleId)}/finding`,
    contextLabel: "Checking analysis finding",
    parse: parseProposedFinding,
    options: { signal: params.signal, timeoutMs: params.timeoutMs },
  });
}

export { sanitizeDetailText };
