import assert from "node:assert/strict";
import { afterEach, describe, it } from "node:test";
import {
  fetchApiLiveness,
  fetchApiReadiness,
  getApiBaseUrl,
  getAudit,
  getEvidenceFile,
  getFinding,
  isLocalApiBaseUrl,
  uploadEvidence,
} from "../src/lib/api";
import {
  BATCH_1_AUDIT_ID,
  BATCH_1_DEV_AUDITOR_USER_ID,
  BATCH_1_DEV_DEALER_USER_ID,
  BATCH_1_RULE_ID,
} from "../src/lib/audit-types";

const originalFetch = globalThis.fetch;

afterEach(() => {
  globalThis.fetch = originalFetch;
});

function createJsonResponse(body: unknown, status: number): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("API client Batch 1 integration and foundation regression", () => {
  it("preserves getApiBaseUrl, fetchApiLiveness, and fetchApiReadiness", async () => {
    assert.equal(getApiBaseUrl(), "http://localhost:8000");

    globalThis.fetch = async (input) => {
      const url = String(input);
      if (url.endsWith("/health/live")) {
        return createJsonResponse(
          { status: "live", service: "auditra-api", version: "0.1.0" },
          200,
        );
      }
      if (url.endsWith("/health/ready")) {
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
      throw new Error(`Unexpected URL: ${url}`);
    };

    const live = await fetchApiLiveness();
    assert.equal(live.kind, "ok");
    const ready = await fetchApiReadiness();
    assert.equal(ready.kind, "ok");
  });

  it("retrieves and validates assigned audit via GET /api/v1/audits/{audit_id}", async () => {
    globalThis.fetch = async (input) => {
      assert.equal(
        String(input),
        `http://localhost:8000/api/v1/audits/${BATCH_1_AUDIT_ID}`,
      );
      return createJsonResponse(
        {
          audit_id: BATCH_1_AUDIT_ID,
          company: { company_id: "comp_voltra", name: "Voltra Electronics Retail" },
          outlet: {
            outlet_id: "outlet_voltra_s17",
            name: "Voltra Electronics - Sector 17 Flagship",
            city: "Chandigarh",
          },
          checklist: { checklist_id: "chk_retail_compliance", version: "1.0.0" },
          assigned_auditor: { user_id: "usr_auditor_01", display_name: "Rohan Kulkarni" },
          status: "assigned",
          due_at: "2026-12-18T18:00:00Z",
          rules: [
            {
              rule_id: BATCH_1_RULE_ID,
              title: "Counter Unobstructed",
              criterion: "Clear counter and approach.",
              required_view: "Full counter and approach.",
              evidence_required: true,
              latest_evidence_id: null,
            },
          ],
        },
        200,
      );
    };

    const res = await getAudit(BATCH_1_AUDIT_ID);
    assert.equal(res.kind, "ok");
    if (res.kind === "ok") {
      assert.equal(res.payload.audit_id, BATCH_1_AUDIT_ID);
    }
  });

  it("uploads evidence with FormData field 'file', no manual Content-Type, and requires HTTP 201", async () => {
    let fetchCalls = 0;
    globalThis.fetch = async (input, init) => {
      fetchCalls += 1;
      assert.equal(
        String(input),
        `http://localhost:8000/api/v1/audits/${BATCH_1_AUDIT_ID}/rules/${BATCH_1_RULE_ID}/evidence`,
      );
      assert.equal(init?.method, "POST");
      assert.ok(init?.body instanceof FormData);
      const uploadedField = (init.body as FormData).get("file");
      assert.ok(uploadedField instanceof File);
      assert.equal(uploadedField.name, "counter.jpg");

      const headers = init.headers as Record<string, string>;
      assert.equal(headers["Content-Type"], undefined);
      assert.equal(headers["content-type"], undefined);

      return createJsonResponse(
        {
          evidence_id: "ev_20261211_s17_counter_01",
          audit_id: BATCH_1_AUDIT_ID,
          rule_id: BATCH_1_RULE_ID,
          uploaded_by: "usr_dealer_s17",
          media_type: "image/jpeg",
          byte_size: 482910,
          private_url: "/api/v1/evidence/ev_20261211_s17_counter_01/file",
          processing_status: "pending",
          uploaded_at: "2026-12-11T14:22:10Z",
        },
        201,
      );
    };

    const file = new File([new Uint8Array([1, 2, 3])], "counter.jpg", {
      type: "image/jpeg",
    });

    const result = await uploadEvidence({
      auditId: BATCH_1_AUDIT_ID,
      ruleId: BATCH_1_RULE_ID,
      file,
    });

    assert.equal(fetchCalls, 1);
    assert.equal(result.kind, "ok");
    if (result.kind === "ok") {
      assert.equal(result.httpStatus, 201);
      assert.equal(result.payload.evidence_id, "ev_20261211_s17_counter_01");
    }
  });

  it("rejects HTTP 200 on uploadEvidence and never auto-retries failed uploads", async () => {
    let calls = 0;
    globalThis.fetch = async () => {
      calls += 1;
      if (calls === 1) {
        return createJsonResponse(
          {
            evidence_id: "ev_1",
            audit_id: BATCH_1_AUDIT_ID,
            rule_id: BATCH_1_RULE_ID,
            uploaded_by: "usr_dealer_s17",
            media_type: "image/jpeg",
            byte_size: 100,
            private_url: "/api/v1/evidence/ev_1/file",
            processing_status: "pending",
            uploaded_at: "2026-12-11T14:22:10Z",
          },
          200,
        );
      }
      return createJsonResponse({ detail: "Storage unavailable" }, 503);
    };

    const file = new File([new Uint8Array([1, 2, 3])], "counter.jpg", {
      type: "image/jpeg",
    });

    const first = await uploadEvidence({
      auditId: BATCH_1_AUDIT_ID,
      ruleId: BATCH_1_RULE_ID,
      file,
    });
    assert.equal(first.kind, "invalid_payload");
    assert.equal(calls, 1);

    const second = await uploadEvidence({
      auditId: BATCH_1_AUDIT_ID,
      ruleId: BATCH_1_RULE_ID,
      file,
    });
    assert.equal(second.kind, "http_error");
    assert.equal(calls, 2);
  });

  it("retrieves binary image via getEvidenceFile and rejects non-image content types", async () => {
    globalThis.fetch = async (input) => {
      assert.equal(
        String(input),
        "http://localhost:8000/api/v1/evidence/ev_01/file",
      );
      return new Response(new Uint8Array([0xff, 0xd8, 0xff]), {
        status: 200,
        headers: { "Content-Type": "image/jpeg" },
      });
    };

    const okRes = await getEvidenceFile({ evidenceId: "ev_01" });
    assert.equal(okRes.kind, "ok");
    if (okRes.kind === "ok") {
      assert.equal(okRes.payload.contentType, "image/jpeg");
      assert.equal(okRes.payload.blob.size, 3);
    }

    globalThis.fetch = async () =>
      new Response("<html>error</html>", {
        status: 200,
        headers: { "Content-Type": "text/html" },
      });

    const badMime = await getEvidenceFile({ evidenceId: "ev_01" });
    assert.equal(badMime.kind, "invalid_payload");
  });

  it("sanitizes stack traces and filesystem paths from error responses", async () => {
    globalThis.fetch = async () =>
      createJsonResponse(
        {
          detail:
            "Traceback (most recent call last): File C:\\Users\\dev\\secret.py line 10",
        },
        500,
      );

    const res = await getFinding({
      auditId: BATCH_1_AUDIT_ID,
      ruleId: BATCH_1_RULE_ID,
    });
    assert.equal(res.kind, "http_error");
    if (res.kind === "http_error") {
      assert.equal(res.detail, null);
    }
  });

  it("attaches X-Auditra-User-Id header when userId is provided and detects local vs remote API URLs", async () => {
    const seenHeaders: Array<Record<string, string>> = [];
    globalThis.fetch = async (_input, init) => {
      seenHeaders.push((init?.headers ?? {}) as Record<string, string>);
      return createJsonResponse(
        {
          finding_id: "fnd_1",
          audit_id: BATCH_1_AUDIT_ID,
          rule_id: BATCH_1_RULE_ID,
          evidence_id: "ev_1",
          processing_status: "pending",
          proposed_outcome: null,
          observation: "Evidence accepted; analysis is pending.",
          advisory_only: true,
        },
        200,
      );
    };

    const res = await getFinding({
      auditId: BATCH_1_AUDIT_ID,
      ruleId: BATCH_1_RULE_ID,
      userId: BATCH_1_DEV_AUDITOR_USER_ID,
    });
    assert.equal(res.kind, "ok");
    assert.equal(seenHeaders[0]["X-Auditra-User-Id"], BATCH_1_DEV_AUDITOR_USER_ID);
    assert.equal(BATCH_1_DEV_DEALER_USER_ID, "usr_dealer_s17");

    assert.equal(isLocalApiBaseUrl("http://localhost:8000"), true);
    assert.equal(isLocalApiBaseUrl("http://127.0.0.1:8000"), true);
    assert.equal(isLocalApiBaseUrl("https://auditra-ai-api.onrender.com"), false);
  });
});
