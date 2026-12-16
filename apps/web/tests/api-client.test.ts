import assert from "node:assert/strict";
import { afterEach, describe, it } from "node:test";
import {
  clearApiAuthHooks,
  fetchApiLiveness,
  fetchApiReadiness,
  getPrivateMediaFile,
  loginWithCredentials,
  logoutSession,
  registerApiAuthHooks,
  saveDealerDraft,
  submitDealerAudit,
  uploadDealerEvidenceB2,
} from "../src/lib/api";

const originalFetch = globalThis.fetch;

afterEach(() => {
  globalThis.fetch = originalFetch;
  clearApiAuthHooks();
});

function createJsonResponse(body: unknown, status: number): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("Batch 2 same-origin proxy API client", () => {
  it("checks health endpoints through /api/proxy/health/* without auth headers", async () => {
    const seenUrls: string[] = [];
    globalThis.fetch = async (input) => {
      seenUrls.push(String(input));
      if (String(input).endsWith("/api/proxy/health/live")) {
        return createJsonResponse(
          { status: "live", service: "auditra-api", version: "0.2.0" },
          200,
        );
      }
      if (String(input).endsWith("/api/proxy/health/ready")) {
        return createJsonResponse(
          {
            status: "ready",
            service: "auditra-api",
            database: "connected",
            detail: null,
          },
          200,
        );
      }
      throw new Error(`Unexpected URL ${String(input)}`);
    };

    const live = await fetchApiLiveness();
    const ready = await fetchApiReadiness();
    assert.equal(live.kind, "ok");
    assert.equal(ready.kind, "ok");
    assert.deepEqual(seenUrls, [
      "/api/proxy/health/live",
      "/api/proxy/health/ready",
    ]);
  });

  it("logs in via /api/proxy/api/v1/auth/login with credentials include and zero X-Auditra-User-Id", async () => {
    let capturedHeaders: Record<string, string> = {};
    let capturedCreds: RequestCredentials | undefined;
    globalThis.fetch = async (input, init) => {
      assert.equal(String(input), "/api/proxy/api/v1/auth/login");
      capturedCreds = init?.credentials;
      capturedHeaders = (init?.headers ?? {}) as Record<string, string>;
      return createJsonResponse(
        {
          account: {
            user_id: "usr_dealer_1",
            email: "dealer@voltra.example",
            full_name: "Asha Mehta",
            role: "DEALER",
            status: "active",
            outlet_id: "out_1",
          },
          csrf_token: "csrf_tok_1",
        },
        200,
      );
    };

    const res = await loginWithCredentials("dealer@voltra.example", "StrongPass!99");
    assert.equal(res.kind, "ok");
    assert.equal(capturedCreds, "include");
    assert.equal(capturedHeaders["X-Auditra-User-Id"], undefined);
  });

  it("attaches X-CSRF-Token on protected mutations, handles 204 logout, and refreshes /auth/me once on CSRF error", async () => {
    let currentCsrf = "csrf_old";
    let meRefreshCount = 0;
    let draftCalls = 0;

    registerApiAuthHooks({
      getCsrfToken: () => currentCsrf,
      onSessionExpired: () => {},
      onCsrfErrorRefresh: async () => {
        meRefreshCount += 1;
        currentCsrf = "csrf_fresh";
      },
    });

    globalThis.fetch = async (input, init) => {
      const url = String(input);
      const headers = (init?.headers ?? {}) as Record<string, string>;
      assert.equal(init?.credentials, "include");
      assert.equal(init?.cache, "no-store");

      if (url === "/api/proxy/api/v1/audits/aud_1/draft") {
        draftCalls += 1;
        assert.equal(headers["X-CSRF-Token"], "csrf_old");
        return createJsonResponse(
          {
            error: {
              code: "CSRF_INVALID",
              message: "CSRF token mismatch.",
              details: null,
              request_id: "req_csrf",
            },
            detail: "CSRF token mismatch.",
          },
          403,
        );
      }

      if (url === "/api/proxy/api/v1/auth/logout") {
        assert.equal(headers["X-CSRF-Token"], "csrf_fresh");
        return new Response(null, { status: 204 });
      }

      throw new Error(`Unexpected URL: ${url}`);
    };

    const draftRes = await saveDealerDraft("aud_1", {
      rule_evidence_map: { rule_1: ["ev_1"] },
      na_requests: [],
    });
    assert.equal(draftCalls, 1);
    assert.equal(meRefreshCount, 1);
    assert.equal(draftRes.kind, "http_error");
    if (draftRes.kind === "http_error") {
      assert.equal(draftRes.category, "csrf_error");
    }

    const logoutRes = await logoutSession();
    assert.equal(logoutRes.kind, "ok");
  });

  it("triggers onSessionExpired on protected 401 and does not trigger it on login 401", async () => {
    let expiredCalls = 0;
    registerApiAuthHooks({
      getCsrfToken: () => "csrf_1",
      onSessionExpired: () => {
        expiredCalls += 1;
      },
      onCsrfErrorRefresh: async () => {},
    });

    globalThis.fetch = async (input) => {
      const url = String(input);
      if (url.endsWith("/auth/login")) {
        return createJsonResponse(
          {
            error: {
              code: "INVALID_CREDENTIALS",
              message: "Invalid email or password.",
              details: null,
              request_id: "req_1",
            },
            detail: "Invalid email or password.",
          },
          401,
        );
      }
      return createJsonResponse({ detail: "Session expired" }, 401);
    };

    const loginRes = await loginWithCredentials("bad@voltra.example", "wrong");
    assert.equal(loginRes.kind, "http_error");
    assert.equal(expiredCalls, 0);

    const submitRes = await submitDealerAudit("aud_1", {
      idempotency_key: "idem_1",
      submission_type: "initial",
    });
    assert.equal(submitRes.kind, "http_error");
    assert.equal(expiredCalls, 1);
  });

  it("uploads dealer evidence with rule_id + file (201) and retrieves legacy WebP/JPEG/PNG private media", async () => {
    globalThis.fetch = async (input, init) => {
      const url = String(input);
      if (url === "/api/proxy/api/v1/audits/aud_1/evidence") {
        assert.ok(init?.body instanceof FormData);
        assert.equal((init.body as FormData).get("rule_id"), "rule_1");
        assert.ok((init.body as FormData).get("file") instanceof File);
        return createJsonResponse(
          {
            evidence_id: "ev_1",
            audit_id: "aud_1",
            rule_id: "rule_1",
            uploaded_by: "usr_d1",
            media_type: "image/jpeg",
            byte_size: 1234,
            private_url: "/api/v1/evidence/ev_1/file",
            quality_warnings: [
              {
                code: "blurry",
                severity: "warning",
                guidance: "Hold the camera steady.",
              },
            ],
            uploaded_at: "2026-12-15T09:00:00Z",
          },
          201,
        );
      }

      if (url === "/api/proxy/api/v1/evidence/ev_legacy_webp/file") {
        return new Response(new Uint8Array([0x52, 0x49, 0x46, 0x46]), {
          status: 200,
          headers: { "Content-Type": "image/webp" },
        });
      }

      return new Response("not found", { status: 404 });
    };

    const file = new File([new Uint8Array([1, 2, 3])], "photo.jpg", {
      type: "image/jpeg",
    });
    const up = await uploadDealerEvidenceB2({
      auditId: "aud_1",
      ruleId: "rule_1",
      file,
    });
    assert.equal(up.kind, "ok");
    if (up.kind === "ok") {
      assert.equal(up.payload.quality_warnings.length, 1);
    }

    const legacyWebp = await getPrivateMediaFile({
      kind: "evidence",
      id: "ev_legacy_webp",
    });
    assert.equal(legacyWebp.kind, "ok");
    if (legacyWebp.kind === "ok") {
      assert.equal(legacyWebp.payload.contentType, "image/webp");
    }
  });

  it("includes replace_evidence_id in multipart FormData when replacing an uploaded image", async () => {
    let seenReplaceId: FormDataEntryValue | null = null;
    globalThis.fetch = async (input, init) => {
      assert.equal(String(input), "/api/proxy/api/v1/audits/aud_1/evidence");
      assert.ok(init?.body instanceof FormData);
      seenReplaceId = (init.body as FormData).get("replace_evidence_id");
      return createJsonResponse(
        {
          evidence_id: "ev_21",
          audit_id: "aud_1",
          rule_id: "rule_1",
          uploaded_by: "usr_d1",
          media_type: "image/png",
          byte_size: 89,
          private_url: "/api/v1/evidence/ev_21/file",
          quality_warnings: [],
          uploaded_at: "2026-12-16T09:00:00Z",
        },
        201,
      );
    };

    const file = new File([new Uint8Array([137, 80, 78, 71])], "replace.png", {
      type: "image/png",
    });
    const res = await uploadDealerEvidenceB2({
      auditId: "aud_1",
      ruleId: "rule_1",
      file,
      replaceEvidenceId: "ev_20",
    });
    assert.equal(res.kind, "ok");
    assert.equal(seenReplaceId, "ev_20");
  });
});
