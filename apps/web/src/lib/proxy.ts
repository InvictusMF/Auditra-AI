const ALLOWED_COOKIES = new Set(["auditra_session", "auditra_csrf"]);
const ALLOWED_METHODS = new Set(["GET", "POST", "PUT", "PATCH", "DELETE"]);
const SAFE_SEGMENT_RE = /^[A-Za-z0-9._-]+$/;

const ALLOWED_V1_PREFIXES = [
  "auth",
  "admin",
  "audits",
  "evidence",
  "reference-images",
  "tasks",
  "analytics",
  "notifications",
  "reports",
  "jobs",
] as const;

const PROXY_DEFAULT_TIMEOUT_MS = 30_000;
const PROXY_UPLOAD_TIMEOUT_MS = 60_000;
const SAFE_ATTACHMENT_NAME_RE = /[^A-Za-z0-9._-]+/g;

export type UpstreamResolution =
  | {
      ok: true;
      url: string;
      normalizedPath: string;
      isBinaryMedia: boolean;
      isReportDownload: boolean;
    }
  | { ok: false; status: number; code: string; message: string };

export function sanitizeContentDispositionFilename(
  headerValue: string | null,
  fallback: string = "auditra-report.pdf",
): string {
  const safeFallback =
    fallback.replace(SAFE_ATTACHMENT_NAME_RE, "-").replace(/^-+|-+$/g, "") ||
    "auditra-report.pdf";
  if (!headerValue) {
    return safeFallback;
  }
  const starMatch = /filename\*\s*=\s*UTF-8''([^;]+)/i.exec(headerValue);
  let candidate = "";
  if (starMatch?.[1]) {
    try {
      candidate = decodeURIComponent(starMatch[1].trim());
    } catch {
      candidate = "";
    }
  }
  if (!candidate) {
    const quotedMatch = /filename\s*=\s*"([^"]+)"/i.exec(headerValue);
    const bareMatch = /filename\s*=\s*([^;\s]+)/i.exec(headerValue);
    candidate = (quotedMatch?.[1] ?? bareMatch?.[1] ?? "").trim();
  }
  // Strip any path segments, control characters, quotes, or semicolons.
  const base = candidate.split(/[/\\]/).pop() ?? "";
  const cleaned = base
    .replace(/[\r\n\0"]/g, "")
    .replace(SAFE_ATTACHMENT_NAME_RE, "-")
    .replace(/^\.+/, "")
    .replace(/-+/g, "-")
    .slice(0, 120);
  if (!cleaned) {
    return safeFallback;
  }
  if (safeFallback.toLowerCase().endsWith(".pdf") && !cleaned.toLowerCase().endsWith(".pdf")) {
    return `${cleaned}.pdf`;
  }
  return cleaned;
}

export function resolveConfiguredBackendBaseUrl(
  override?: string,
): { ok: true; baseUrl: string } | { ok: false; message: string } {
  const raw = (override ?? process.env.BACKEND_API_BASE_URL ?? "").trim();
  const candidate =
    raw.length > 0
      ? raw
      : process.env.VERCEL
        ? ""
        : "http://localhost:8000";

  if (!candidate) {
    return {
      ok: false,
      message: "Backend API target is not configured on the server.",
    };
  }

  try {
    const parsed = new URL(candidate);
    if (
      (parsed.protocol !== "http:" && parsed.protocol !== "https:") ||
      parsed.username ||
      parsed.password ||
      parsed.search ||
      parsed.hash
    ) {
      return {
        ok: false,
        message: "Server backend target configuration is invalid.",
      };
    }
    return {
      ok: true,
      baseUrl: parsed.origin + parsed.pathname.replace(/\/+$/, ""),
    };
  } catch {
    return {
      ok: false,
      message: "Server backend target configuration is invalid.",
    };
  }
}

export function resolveUpstreamTarget(
  rawSegments: readonly string[],
  search: string,
  backendBaseUrl: string,
): UpstreamResolution {
  if (!Array.isArray(rawSegments) || rawSegments.length === 0) {
    return {
      ok: false,
      status: 400,
      code: "INVALID_PROXY_PATH",
      message: "Proxy path cannot be empty.",
    };
  }

  const normalizedSegments: string[] = [];
  for (const rawSeg of rawSegments) {
    if (
      !rawSeg ||
      rawSeg.includes("\\") ||
      rawSeg.includes("/") ||
      rawSeg.includes("@") ||
      rawSeg.includes("://") ||
      rawSeg === "." ||
      rawSeg === ".."
    ) {
      return {
        ok: false,
        status: 400,
        code: "INVALID_PROXY_PATH",
        message: "Malformed proxy path segment.",
      };
    }

    let decoded: string;
    try {
      decoded = decodeURIComponent(rawSeg);
    } catch {
      return {
        ok: false,
        status: 400,
        code: "INVALID_PROXY_PATH",
        message: "Invalid percent-encoded path segment.",
      };
    }

    if (
      !decoded ||
      decoded === "." ||
      decoded === ".." ||
      decoded.includes("/") ||
      decoded.includes("\\") ||
      decoded.includes("%") ||
      decoded.includes("\0") ||
      !SAFE_SEGMENT_RE.test(decoded)
    ) {
      return {
        ok: false,
        status: 400,
        code: "INVALID_PROXY_PATH",
        message: "Disallowed characters in proxy path.",
      };
    }
    normalizedSegments.push(encodeURIComponent(decoded));
  }

  const normalizedPath = `/${normalizedSegments.join("/")}`;
  const isHealth =
    normalizedPath === "/health/live" || normalizedPath === "/health/ready";
  const isV1 =
    normalizedSegments.length >= 3 &&
    normalizedSegments[0] === "api" &&
    normalizedSegments[1] === "v1" &&
    (ALLOWED_V1_PREFIXES as readonly string[]).includes(normalizedSegments[2]);

  if (!isHealth && !isV1) {
    return {
      ok: false,
      status: 404,
      code: "ROUTE_NOT_PROXYABLE",
      message: "Requested path is outside the allowed API surface.",
    };
  }

  if (search && !search.startsWith("?")) {
    return {
      ok: false,
      status: 400,
      code: "INVALID_QUERY_STRING",
      message: "Malformed query string.",
    };
  }

  const isReportDownload =
    /^\/api\/v1\/reports\/[^/]+\/download$/.test(normalizedPath);
  const isBinaryMedia =
    isReportDownload ||
    (normalizedPath.endsWith("/file") &&
      (normalizedPath.startsWith("/api/v1/evidence/") ||
        normalizedPath.startsWith("/api/v1/reference-images/")));

  return {
    ok: true,
    url: `${backendBaseUrl}${normalizedPath}${search}`,
    normalizedPath,
    isBinaryMedia,
    isReportDownload,
  };
}

export function filterAuditraCookies(rawCookieHeader: string | null): string | null {
  if (!rawCookieHeader) {
    return null;
  }
  const kept: string[] = [];
  for (const part of rawCookieHeader.split(";")) {
    const trimmed = part.trim();
    if (!trimmed) {
      continue;
    }
    const eqIndex = trimmed.indexOf("=");
    if (eqIndex <= 0) {
      continue;
    }
    const name = trimmed.slice(0, eqIndex).trim();
    if (ALLOWED_COOKIES.has(name)) {
      kept.push(`${name}=${trimmed.slice(eqIndex + 1).trim()}`);
    }
  }
  return kept.length > 0 ? kept.join("; ") : null;
}

export function sanitizeProxySetCookie(
  rawSetCookie: string,
  requestIsHttps: boolean,
): string {
  const parts = rawSetCookie
    .split(";")
    .map((p) => p.trim())
    .filter(Boolean);
  if (parts.length === 0) {
    return rawSetCookie;
  }

  const nameValue = parts[0];
  let hasPath = false;
  let hasSecure = false;
  const keptAttrs: string[] = [];

  for (const attr of parts.slice(1)) {
    const lower = attr.toLowerCase();
    if (lower.startsWith("domain=")) {
      // Strip Domain so the browser keeps host-only cookie compatibility on the Next.js origin.
      continue;
    }
    if (lower.startsWith("path=")) {
      hasPath = true;
      keptAttrs.push("Path=/");
      continue;
    }
    if (lower === "secure") {
      hasSecure = true;
      if (requestIsHttps) {
        keptAttrs.push("Secure");
      }
      continue;
    }
    keptAttrs.push(attr);
  }

  if (!hasPath) {
    keptAttrs.push("Path=/");
  }
  if (requestIsHttps && !hasSecure) {
    keptAttrs.push("Secure");
  }

  return [nameValue, ...keptAttrs].join("; ");
}

function jsonProxyError(
  status: number,
  code: string,
  message: string,
): Response {
  return new Response(
    JSON.stringify({
      error: {
        code,
        message,
        details: null,
        request_id: null,
      },
      detail: message,
    }),
    {
      status,
      headers: {
        "Content-Type": "application/json",
        "Cache-Control": "no-store",
      },
    },
  );
}

export async function forwardProxyRequest(
  request: Request,
  rawSegments: readonly string[],
  options: {
    backendBaseUrl?: string;
    timeoutMs?: number;
  } = {},
): Promise<Response> {
  if (!ALLOWED_METHODS.has(request.method)) {
    return jsonProxyError(405, "METHOD_NOT_ALLOWED", "HTTP method is not allowed.");
  }

  const baseCheck = resolveConfiguredBackendBaseUrl(options.backendBaseUrl);
  if (!baseCheck.ok) {
    return jsonProxyError(503, "PROXY_MISCONFIGURED", baseCheck.message);
  }

  const reqUrl = new URL(request.url);
  const resolved = resolveUpstreamTarget(
    rawSegments,
    reqUrl.search,
    baseCheck.baseUrl,
  );
  if (!resolved.ok) {
    return jsonProxyError(resolved.status, resolved.code, resolved.message);
  }

  const forwardHeaders = new Headers();
  const accept = request.headers.get("accept");
  if (accept) {
    forwardHeaders.set("Accept", accept);
  }
  const contentType = request.headers.get("content-type");
  if (contentType) {
    forwardHeaders.set("Content-Type", contentType);
  }
  const contentLength = request.headers.get("content-length");
  if (contentLength) {
    forwardHeaders.set("Content-Length", contentLength);
  }
  // Preserve actual Origin without forging one.
  const origin = request.headers.get("origin");
  if (origin) {
    forwardHeaders.set("Origin", origin);
  }
  const csrfToken = request.headers.get("x-csrf-token");
  if (csrfToken) {
    forwardHeaders.set("X-CSRF-Token", csrfToken);
  }
  const ifMatch = request.headers.get("if-match");
  if (ifMatch) {
    forwardHeaders.set("If-Match", ifMatch);
  }
  const idempotencyKey = request.headers.get("idempotency-key");
  if (idempotencyKey) {
    forwardHeaders.set("Idempotency-Key", idempotencyKey);
  }
  const filteredCookie = filterAuditraCookies(request.headers.get("cookie"));
  if (filteredCookie) {
    forwardHeaders.set("Cookie", filteredCookie);
  }

  const isUpload =
    request.method === "POST" &&
    (resolved.normalizedPath.endsWith("/evidence") ||
      resolved.normalizedPath.endsWith("/proof-evidence") ||
      resolved.normalizedPath.endsWith("/finalize") ||
      resolved.normalizedPath.endsWith("/reference-image") ||
      resolved.normalizedPath.endsWith("/checklists/import") ||
      resolved.normalizedPath.endsWith("/checklists/import/preview"));
  const timeoutMs =
    options.timeoutMs ??
    (isUpload ? PROXY_UPLOAD_TIMEOUT_MS : PROXY_DEFAULT_TIMEOUT_MS);

  const abortController = new AbortController();
  let timedOut = false;
  const onRequestAbort = () => abortController.abort();
  if (request.signal.aborted) {
    abortController.abort();
  } else {
    request.signal.addEventListener("abort", onRequestAbort, { once: true });
  }
  const timer = setTimeout(() => {
    timedOut = true;
    abortController.abort();
  }, timeoutMs);

  const hasBody =
    request.method !== "GET" &&
    request.method !== "HEAD" &&
    request.body !== null;

  try {
    const fetchInit: RequestInit & { duplex?: "half" } = {
      method: request.method,
      headers: forwardHeaders,
      cache: "no-store",
      redirect: "manual",
      signal: abortController.signal,
    };
    if (hasBody) {
      fetchInit.body = request.body;
      fetchInit.duplex = "half";
    }

    const upstreamRes = await fetch(resolved.url, fetchInit);

    if (upstreamRes.status >= 300 && upstreamRes.status < 400) {
      return jsonProxyError(
        502,
        "UPSTREAM_REDIRECT_BLOCKED",
        "Upstream redirect was blocked by the API proxy.",
      );
    }

    const responseHeaders = new Headers();
    const resContentType = upstreamRes.headers.get("content-type");
    if (resContentType) {
      responseHeaders.set("Content-Type", resContentType);
    }
    const reqId = upstreamRes.headers.get("x-request-id");
    if (reqId) {
      responseHeaders.set("X-Request-Id", reqId);
    }
    const retryAfter = upstreamRes.headers.get("retry-after");
    if (retryAfter) {
      responseHeaders.set("Retry-After", retryAfter);
    }
    const etag = upstreamRes.headers.get("etag");
    if (etag) {
      responseHeaders.set("ETag", etag);
    }
    const idempotentReplay = upstreamRes.headers.get("x-idempotent-replay");
    if (idempotentReplay) {
      responseHeaders.set("X-Idempotent-Replay", idempotentReplay);
    }

    if (resolved.isBinaryMedia) {
      responseHeaders.set("Cache-Control", "private, no-store");
      responseHeaders.set("X-Content-Type-Options", "nosniff");
      const contentLengthHeader = upstreamRes.headers.get("content-length");
      if (contentLengthHeader) {
        responseHeaders.set("Content-Length", contentLengthHeader);
      }
      if (resolved.isReportDownload && upstreamRes.ok) {
        const safeName = sanitizeContentDispositionFilename(
          upstreamRes.headers.get("content-disposition"),
          "auditra-report.pdf",
        );
        responseHeaders.set(
          "Content-Disposition",
          `attachment; filename="${safeName}"`,
        );
      }
    } else {
      responseHeaders.set("Cache-Control", "no-store");
    }

    const requestIsHttps =
      reqUrl.protocol === "https:" ||
      request.headers.get("x-forwarded-proto") === "https";

    const rawSetCookies =
      typeof upstreamRes.headers.getSetCookie === "function"
        ? upstreamRes.headers.getSetCookie()
        : [];
    for (const cookieStr of rawSetCookies) {
      responseHeaders.append(
        "Set-Cookie",
        sanitizeProxySetCookie(cookieStr, requestIsHttps),
      );
    }

    if (upstreamRes.status === 204 || upstreamRes.status === 304) {
      return new Response(null, {
        status: upstreamRes.status,
        headers: responseHeaders,
      });
    }

    return new Response(upstreamRes.body, {
      status: upstreamRes.status,
      headers: responseHeaders,
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") {
      if (timedOut) {
        return jsonProxyError(
          504,
          "UPSTREAM_TIMEOUT",
          "The backend service did not respond before the proxy timeout.",
        );
      }
      return jsonProxyError(
        499,
        "REQUEST_CANCELLED",
        "The request was cancelled.",
      );
    }
    return jsonProxyError(
      502,
      "UPSTREAM_UNREACHABLE",
      "Unable to reach the backend service.",
    );
  } finally {
    clearTimeout(timer);
    request.signal.removeEventListener("abort", onRequestAbort);
  }
}
