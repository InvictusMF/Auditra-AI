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
      checkedAt: string;
    };

const DEFAULT_API_BASE_URL = "http://localhost:8000";
const DEFAULT_TIMEOUT_MS = 4000;

export function getApiBaseUrl(): string {
  const configured = process.env.NEXT_PUBLIC_API_BASE_URL?.trim();
  const base = configured && configured.length > 0 ? configured : DEFAULT_API_BASE_URL;
  return base.replace(/\/+$/, "");
}

async function fetchJsonWithTimeout<T>(
  path: string,
  timeoutMs: number = DEFAULT_TIMEOUT_MS,
): Promise<EndpointCheckResult<T>> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  const url = `${getApiBaseUrl()}${path}`;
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

    let parsedBody: unknown = null;
    try {
      parsedBody = await response.json();
    } catch {
      parsedBody = null;
    }

    if (response.ok) {
      return {
        kind: "ok",
        httpStatus: response.status,
        payload: parsedBody as T,
        checkedAt,
      };
    }

    const detail =
      typeof parsedBody === "object" &&
      parsedBody !== null &&
      "detail" in parsedBody &&
      typeof (parsedBody as { detail: unknown }).detail === "string"
        ? (parsedBody as { detail: string }).detail
        : null;

    return {
      kind: "http_error",
      httpStatus: response.status,
      message: `API responded with HTTP ${response.status}.`,
      detail,
      checkedAt,
    };
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") {
      return {
        kind: "network_error",
        message: `Request timed out after ${timeoutMs} ms.`,
        checkedAt,
      };
    }
    return {
      kind: "network_error",
      message: "Unable to reach the API server.",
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
