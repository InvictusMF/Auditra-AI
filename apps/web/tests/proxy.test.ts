import assert from "node:assert/strict";
import http from "node:http";
import { after, before, describe, it } from "node:test";
import {
  forwardProxyRequest,
  resolveUpstreamTarget,
  sanitizeContentDispositionFilename,
} from "../src/lib/proxy";

describe("Same-origin API proxy security and streaming", () => {
  let server: http.Server;
  let baseUrl = "";
  let lastRequestInfo: {
    method?: string;
    url?: string;
    headers: http.IncomingHttpHeaders;
    body: Buffer;
  } = { headers: {}, body: Buffer.alloc(0) };

  before(async () => {
    server = http.createServer(async (req, res) => {
      const chunks: Buffer[] = [];
      for await (const chunk of req) {
        chunks.push(Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk));
      }
      lastRequestInfo = {
        method: req.method,
        url: req.url,
        headers: req.headers,
        body: Buffer.concat(chunks),
      };

      if (req.url === "/api/v1/auth/login") {
        res.statusCode = 200;
        res.setHeader("Content-Type", "application/json");
        res.setHeader("Set-Cookie", [
          "auditra_session=sess_123; Path=/; HttpOnly; SameSite=Lax; Domain=api.internal",
          "auditra_csrf=csrf_456; Path=/; SameSite=Lax",
        ]);
        res.end(JSON.stringify({ ok: true }));
        return;
      }

      if (req.url === "/api/v1/auth/logout") {
        res.statusCode = 204;
        res.setHeader(
          "Set-Cookie",
          "auditra_session=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax",
        );
        res.end();
        return;
      }

      if (req.url === "/api/v1/evidence/ev_bin/file") {
        res.statusCode = 200;
        res.setHeader("Content-Type", "image/jpeg");
        res.end(Buffer.from([0xff, 0xd8, 0xff, 0xe0, 0x00, 0x10]));
        return;
      }

      if (req.url === "/api/v1/redirect-evil" || req.url === "/api/v1/audits/redirect-test") {
        res.statusCode = 302;
        res.setHeader("Location", "https://evil.example.com/steal");
        res.end();
        return;
      }

      if (req.url === "/api/v1/reports/rpt_demo/download") {
        res.statusCode = 200;
        res.setHeader("Content-Type", "application/pdf");
        res.setHeader(
          "Content-Disposition",
          'attachment; filename="../evil/report name.pdf"',
        );
        res.end(Buffer.from("%PDF-1.4\n%fake"));
        return;
      }

      if (req.url === "/api/v1/tasks/task_sign/decision") {
        res.statusCode = 200;
        res.setHeader("Content-Type", "application/json");
        res.setHeader("ETag", '"3"');
        res.setHeader("X-Idempotent-Replay", "true");
        res.end(
          JSON.stringify({
            ifMatch: req.headers["if-match"],
            idempotencyKey: req.headers["idempotency-key"],
          }),
        );
        return;
      }

      if (req.url?.startsWith("/api/v1/audits")) {
        res.statusCode = 200;
        res.setHeader("Content-Type", "application/json");
        res.end(JSON.stringify({ url: req.url, headers: req.headers }));
        return;
      }

      res.statusCode = 404;
      res.end(JSON.stringify({ detail: "Not found" }));
    });

    await new Promise<void>((resolve) => {
      server.listen(0, "127.0.0.1", () => {
        const addr = server.address();
        if (addr && typeof addr === "object") {
          baseUrl = `http://127.0.0.1:${addr.port}`;
        }
        resolve();
      });
    });
  });

  after(async () => {
    await new Promise<void>((resolve) => server.close(() => resolve()));
  });

  it("rejects traversal, embedded hosts, and non-allowlisted upstream paths", () => {
    assert.equal(resolveUpstreamTarget(["..", "etc", "passwd"], "", baseUrl).ok, false);
    assert.equal(resolveUpstreamTarget(["api", "v1", "..", "admin"], "", baseUrl).ok, false);
    assert.equal(resolveUpstreamTarget(["api", "v1", "%2e%2e", "audits"], "", baseUrl).ok, false);
    assert.equal(resolveUpstreamTarget(["https://evil.com"], "", baseUrl).ok, false);
    assert.equal(resolveUpstreamTarget(["internal", "secret"], "", baseUrl).ok, false);

    const allowedHealth = resolveUpstreamTarget(["health", "ready"], "", baseUrl);
    assert.equal(allowedHealth.ok, true);

    const allowedQuery = resolveUpstreamTarget(
      ["api", "v1", "audits"],
      "?page=2&status=submitted",
      baseUrl,
    );
    assert.equal(allowedQuery.ok, true);
    if (allowedQuery.ok) {
      assert.equal(
        allowedQuery.url,
        `${baseUrl}/api/v1/audits?page=2&status=submitted`,
      );
    }
  });

  it("filters unrelated cookies and arbitrary headers while preserving Auditra cookies, Origin, and X-CSRF-Token", async () => {
    const req = new Request("http://localhost:3000/api/proxy/api/v1/audits?page=1", {
      method: "GET",
      headers: {
        Cookie: "unrelated_tracker=xyz; auditra_session=s1; auditra_csrf=c1",
        Origin: "http://localhost:3000",
        "X-CSRF-Token": "c1",
        "X-Auditra-User-Id": "usr_spoof",
        "X-Custom-Evil": "drop-me",
      },
    });

    const res = await forwardProxyRequest(req, ["api", "v1", "audits"], {
      backendBaseUrl: baseUrl,
    });
    assert.equal(res.status, 200);
    assert.equal(lastRequestInfo.headers.cookie, "auditra_session=s1; auditra_csrf=c1");
    assert.equal(lastRequestInfo.headers.origin, "http://localhost:3000");
    assert.equal(lastRequestInfo.headers["x-csrf-token"], "c1");
    assert.equal(lastRequestInfo.headers["x-auditra-user-id"], undefined);
    assert.equal(lastRequestInfo.headers["x-custom-evil"], undefined);
    assert.equal(res.headers.get("cache-control"), "no-store");
  });

  it("preserves multiple Set-Cookie headers separately and strips upstream Domain for host-only cookies", async () => {
    const req = new Request("http://localhost:3000/api/proxy/api/v1/auth/login", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Origin: "http://localhost:3000",
      },
      body: JSON.stringify({ email: "a@b.com", password: "secret" }),
    });

    const res = await forwardProxyRequest(req, ["api", "v1", "auth", "login"], {
      backendBaseUrl: baseUrl,
    });
    assert.equal(res.status, 200);
    const setCookies = res.headers.getSetCookie();
    assert.equal(setCookies.length, 2);
    assert.ok(setCookies[0].includes("auditra_session=sess_123"));
    assert.ok(setCookies[0].includes("HttpOnly"));
    assert.equal(/Domain=/i.test(setCookies[0]), false);
    assert.ok(setCookies[1].includes("auditra_csrf=csrf_456"));
  });

  it("preserves bodyless 204 responses and binary image fidelity with private no-store + nosniff", async () => {
    const logoutReq = new Request("http://localhost:3000/api/proxy/api/v1/auth/logout", {
      method: "POST",
      headers: { "X-CSRF-Token": "c1" },
    });
    const logoutRes = await forwardProxyRequest(
      logoutReq,
      ["api", "v1", "auth", "logout"],
      { backendBaseUrl: baseUrl },
    );
    assert.equal(logoutRes.status, 204);
    assert.equal(logoutRes.body, null);
    assert.equal(logoutRes.headers.getSetCookie().length, 1);

    const imgReq = new Request(
      "http://localhost:3000/api/proxy/api/v1/evidence/ev_bin/file",
      { method: "GET" },
    );
    const imgRes = await forwardProxyRequest(
      imgReq,
      ["api", "v1", "evidence", "ev_bin", "file"],
      { backendBaseUrl: baseUrl },
    );
    assert.equal(imgRes.status, 200);
    assert.equal(imgRes.headers.get("content-type"), "image/jpeg");
    assert.equal(imgRes.headers.get("cache-control"), "private, no-store");
    assert.equal(imgRes.headers.get("x-content-type-options"), "nosniff");
    const bytes = new Uint8Array(await imgRes.arrayBuffer());
    assert.deepEqual(bytes, new Uint8Array([0xff, 0xd8, 0xff, 0xe0, 0x00, 0x10]));
  });

  it("blocks non-allowlisted paths and arbitrary upstream 3xx redirects", async () => {
    const nonAllowlistedReq = new Request(
      "http://localhost:3000/api/proxy/api/v1/redirect-evil",
      { method: "GET" },
    );
    const nonAllowlistedRes = await forwardProxyRequest(
      nonAllowlistedReq,
      ["api", "v1", "redirect-evil"],
      { backendBaseUrl: baseUrl },
    );
    assert.equal(nonAllowlistedRes.status, 404);

    const redirectReq = new Request(
      "http://localhost:3000/api/proxy/api/v1/audits/redirect-test",
      { method: "GET" },
    );
    const redirectRes = await forwardProxyRequest(
      redirectReq,
      ["api", "v1", "audits", "redirect-test"],
      { backendBaseUrl: baseUrl },
    );
    assert.equal(redirectRes.status, 502);
    const payload = (await redirectRes.json()) as { error?: { code?: string } };
    assert.equal(payload.error?.code, "UPSTREAM_REDIRECT_BLOCKED");
  });

  it("allows Batch 3 prefixes, forwards If-Match/Idempotency-Key/ETag/X-Idempotent-Replay, and sanitizes PDF downloads", async () => {
    for (const prefix of ["tasks", "analytics", "notifications", "reports", "jobs"]) {
      const okRes = resolveUpstreamTarget(["api", "v1", prefix], "", baseUrl);
      assert.equal(okRes.ok, true, `expected ${prefix} to be allowlisted`);
    }
    assert.equal(
      resolveUpstreamTarget(["api", "v1", "secret-internal"], "", baseUrl).ok,
      false,
    );

    const mutReq = new Request(
      "http://localhost:3000/api/proxy/api/v1/tasks/task_sign/decision",
      {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": "c1",
          "If-Match": '"2"',
          "Idempotency-Key": "idem_abc_123",
        },
        body: JSON.stringify({ proof_id: "proof_1", decision: "accept", reason: "Clean" }),
      },
    );
    const mutRes = await forwardProxyRequest(
      mutReq,
      ["api", "v1", "tasks", "task_sign", "decision"],
      { backendBaseUrl: baseUrl },
    );
    assert.equal(mutRes.status, 200);
    assert.equal(mutRes.headers.get("etag"), '"3"');
    assert.equal(mutRes.headers.get("x-idempotent-replay"), "true");
    const echoed = (await mutRes.json()) as { ifMatch: string; idempotencyKey: string };
    assert.equal(echoed.ifMatch, '"2"');
    assert.equal(echoed.idempotencyKey, "idem_abc_123");

    const pdfReq = new Request(
      "http://localhost:3000/api/proxy/api/v1/reports/rpt_demo/download",
      { method: "GET" },
    );
    const pdfRes = await forwardProxyRequest(
      pdfReq,
      ["api", "v1", "reports", "rpt_demo", "download"],
      { backendBaseUrl: baseUrl },
    );
    assert.equal(pdfRes.status, 200);
    assert.equal(pdfRes.headers.get("content-type"), "application/pdf");
    assert.equal(pdfRes.headers.get("cache-control"), "private, no-store");
    assert.equal(pdfRes.headers.get("x-content-type-options"), "nosniff");
    assert.equal(
      pdfRes.headers.get("content-disposition"),
      'attachment; filename="report-name.pdf"',
    );
    assert.equal(
      sanitizeContentDispositionFilename('attachment; filename="../../etc/passwd"'),
      "passwd.pdf",
    );
    assert.equal(
      sanitizeContentDispositionFilename('attachment; filename="bad\r\nheader.pdf"'),
      "badheader.pdf",
    );
    assert.equal(sanitizeContentDispositionFilename(null), "auditra-report.pdf");
  });
});
