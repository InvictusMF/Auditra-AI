import assert from "node:assert/strict";
import { describe, it } from "node:test";
import {
  BATCH_1_AUDIT_ID,
  BATCH_1_OUTLET_ID,
  BATCH_1_RULE_ID,
  doesFindingMatchContext,
  parseAssignedAudit,
  parseProposedFinding,
  parseUploadedEvidence,
  validateBatch1AuditScope,
} from "../src/lib/audit-types";
import {
  formatByteSize,
  isTrustedEvidenceUrl,
  validateEvidenceFile,
} from "../src/lib/evidence-validation";

function makeValidAuditPayload() {
  return {
    audit_id: BATCH_1_AUDIT_ID,
    company: {
      company_id: "comp_voltra",
      name: "Voltra Electronics Retail",
    },
    outlet: {
      outlet_id: BATCH_1_OUTLET_ID,
      name: "Voltra Electronics - Sector 17 Flagship",
      city: "Chandigarh",
    },
    checklist: {
      checklist_id: "chk_retail_compliance",
      version: "1.0.0",
    },
    assigned_auditor: {
      user_id: "usr_auditor_01",
      display_name: "Rohan Kulkarni",
    },
    status: "assigned",
    due_at: "2026-12-18T18:00:00Z",
    rules: [
      {
        rule_id: BATCH_1_RULE_ID,
        title: "Counter Unobstructed",
        criterion: "Checkout counter surface and customer approach must be clear.",
        required_view: "Full checkout counter and unobstructed customer approach captured in one frame.",
        evidence_required: true,
        latest_evidence_id: null,
      },
    ],
  };
}

describe("validateEvidenceFile", () => {
  it("accepts JPEG (.jpg and .jpeg), PNG (.png), and WebP (.webp)", () => {
    const jpg = validateEvidenceFile({
      name: "counter.jpg",
      type: "image/jpeg",
      size: 1024,
    });
    assert.deepEqual(jpg, { valid: true, mediaType: "image/jpeg" });

    const jpeg = validateEvidenceFile({
      name: "COUNTER.JPEG",
      type: "image/jpeg",
      size: 2048,
    });
    assert.deepEqual(jpeg, { valid: true, mediaType: "image/jpeg" });

    const png = validateEvidenceFile({
      name: "counter.png",
      type: "image/png",
      size: 4096,
    });
    assert.deepEqual(png, { valid: true, mediaType: "image/png" });

    const webp = validateEvidenceFile({
      name: "counter.webp",
      type: "image/webp",
      size: 8192,
    });
    assert.deepEqual(webp, { valid: true, mediaType: "image/webp" });
  });

  it("accepts allowed extension when OS omits MIME type", () => {
    const res = validateEvidenceFile({
      name: "counter.webp",
      type: "",
      size: 512,
    });
    assert.deepEqual(res, { valid: true, mediaType: "image/webp" });
  });

  it("rejects empty files and unsupported formats", () => {
    const empty = validateEvidenceFile({
      name: "counter.jpg",
      type: "image/jpeg",
      size: 0,
    });
    assert.equal(empty.valid, false);

    const gif = validateEvidenceFile({
      name: "counter.gif",
      type: "image/gif",
      size: 1024,
    });
    assert.equal(gif.valid, false);

    const pdf = validateEvidenceFile({
      name: "report.pdf",
      type: "application/pdf",
      size: 1024,
    });
    assert.equal(pdf.valid, false);

    const mismatched = validateEvidenceFile({
      name: "fake.png",
      type: "image/jpeg",
      size: 1024,
    });
    assert.equal(mismatched.valid, false);
  });
});

describe("formatByteSize and isTrustedEvidenceUrl", () => {
  it("formats bytes cleanly", () => {
    assert.equal(formatByteSize(512), "512 B");
    assert.equal(formatByteSize(2048), "2.0 KB");
    assert.equal(formatByteSize(1024 * 1024 * 1.5), "1.50 MB");
  });

  it("allows relative and same-origin private evidence URLs and rejects untrusted origins", () => {
    assert.deepEqual(
      isTrustedEvidenceUrl(
        "/api/v1/evidence/ev_01/file",
        "http://localhost:8000",
      ),
      {
        valid: true,
        resolvedUrl: "http://localhost:8000/api/v1/evidence/ev_01/file",
      },
    );

    assert.equal(
      isTrustedEvidenceUrl(
        "https://evil.example.com/api/v1/evidence/ev_01/file",
        "http://localhost:8000",
      ).valid,
      false,
    );

    assert.equal(
      isTrustedEvidenceUrl(
        "javascript:alert(1)",
        "http://localhost:8000",
      ).valid,
      false,
    );

    assert.equal(
      isTrustedEvidenceUrl(
        "/static/uploads/ev_01.jpg",
        "http://localhost:8000",
      ).valid,
      false,
    );
  });
});

describe("Batch 1 contract parsers and scope validation", () => {
  it("validates expected Batch 1 audit and rule scope", () => {
    const parsed = parseAssignedAudit(makeValidAuditPayload());
    assert.ok(parsed);
    const scope = validateBatch1AuditScope(parsed);
    assert.equal(scope.ok, true);
  });

  it("rejects unexpected audit, outlet, or missing rule", () => {
    const wrongAudit = parseAssignedAudit({
      ...makeValidAuditPayload(),
      audit_id: "aud_other",
    });
    assert.ok(wrongAudit);
    assert.equal(validateBatch1AuditScope(wrongAudit).ok, false);

    const wrongOutlet = parseAssignedAudit({
      ...makeValidAuditPayload(),
      outlet: { outlet_id: "outlet_other", name: "Other" },
    });
    assert.ok(wrongOutlet);
    assert.equal(validateBatch1AuditScope(wrongOutlet).ok, false);

    const missingRule = parseAssignedAudit({
      ...makeValidAuditPayload(),
      rules: [],
    });
    assert.ok(missingRule);
    assert.equal(validateBatch1AuditScope(missingRule).ok, false);
  });

  it("enforces ProposedFinding advisory_only and processing_status/proposed_outcome invariants", () => {
    const validCompleted = parseProposedFinding({
      finding_id: "fnd_1",
      audit_id: BATCH_1_AUDIT_ID,
      rule_id: BATCH_1_RULE_ID,
      evidence_id: "ev_1",
      processing_status: "completed",
      proposed_outcome: "insufficient_evidence",
      observation: "Cropped above floor level.",
      advisory_only: true,
    });
    assert.ok(validCompleted);
    assert.equal(
      doesFindingMatchContext(validCompleted, {
        auditId: BATCH_1_AUDIT_ID,
        ruleId: BATCH_1_RULE_ID,
        evidenceId: "ev_1",
      }),
      true,
    );

    // Completed with null outcome must fail validation
    assert.equal(
      parseProposedFinding({
        finding_id: "fnd_1",
        audit_id: BATCH_1_AUDIT_ID,
        rule_id: BATCH_1_RULE_ID,
        evidence_id: "ev_1",
        processing_status: "completed",
        proposed_outcome: null,
        observation: "Missing outcome.",
        advisory_only: true,
      }),
      null,
    );

    // Non-completed with non-null outcome must fail validation
    assert.equal(
      parseProposedFinding({
        finding_id: "fnd_1",
        audit_id: BATCH_1_AUDIT_ID,
        rule_id: BATCH_1_RULE_ID,
        evidence_id: "ev_1",
        processing_status: "provider_unavailable",
        proposed_outcome: "pass",
        observation: "Should not carry outcome.",
        advisory_only: true,
      }),
      null,
    );

    // advisory_only !== true must fail validation
    assert.equal(
      parseProposedFinding({
        finding_id: "fnd_1",
        audit_id: BATCH_1_AUDIT_ID,
        rule_id: BATCH_1_RULE_ID,
        evidence_id: "ev_1",
        processing_status: "completed",
        proposed_outcome: "pass",
        observation: "Looks clear.",
        advisory_only: false,
      }),
      null,
    );
  });

  it("parses valid UploadedEvidence payload", () => {
    const uploaded = parseUploadedEvidence({
      evidence_id: "ev_20261211_s17_counter_01",
      audit_id: BATCH_1_AUDIT_ID,
      rule_id: BATCH_1_RULE_ID,
      uploaded_by: "usr_dealer_s17",
      media_type: "image/jpeg",
      byte_size: 482910,
      private_url: "/api/v1/evidence/ev_20261211_s17_counter_01/file",
      processing_status: "pending",
      uploaded_at: "2026-12-11T14:22:10Z",
    });
    assert.ok(uploaded);
    assert.equal(uploaded.evidence_id, "ev_20261211_s17_counter_01");
  });
});
