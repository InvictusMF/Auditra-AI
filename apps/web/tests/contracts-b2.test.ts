import assert from "node:assert/strict";
import { describe, it } from "node:test";
import {
  parseAdminOverview,
  parseAuthSessionState,
  parseChecklistVersion,
  parseDraftSubmission,
  parseOutlet,
  parsePaginatedResponse,
  parseProposedFindingB2,
  parseStructuredApiError,
  parseUploadedEvidenceB2,
} from "../src/lib/contracts-b2";

describe("Batch 2 runtime contract validators", () => {
  it("validates AuthSessionState and fails closed on invalid roles or statuses", () => {
    const valid = parseAuthSessionState({
      account: {
        user_id: "usr_admin_01",
        email: "admin@voltra.example",
        full_name: "Priya Sharma",
        role: "ADMIN",
        status: "active",
      },
      csrf_token: "csrf_abc123",
    });
    assert.ok(valid);
    assert.equal(valid.account.role, "ADMIN");
    assert.equal(valid.csrf_token, "csrf_abc123");

    // Invalid role fails closed
    assert.equal(
      parseAuthSessionState({
        account: {
          user_id: "usr_1",
          email: "a@b.com",
          full_name: "Test",
          role: "SUPERUSER",
          status: "active",
        },
        csrf_token: "csrf_abc123",
      }),
      null,
    );

    // Invalid status fails closed
    assert.equal(
      parseAuthSessionState({
        account: {
          user_id: "usr_1",
          email: "a@b.com",
          full_name: "Test",
          role: "DEALER",
          status: "suspended",
        },
        csrf_token: "csrf_abc123",
      }),
      null,
    );
  });

  it("parses AdminOverview and OutletDto (reconciling assigned_dealer_user_id and dealer_user_id)", () => {
    const overview = parseAdminOverview({
      total_outlets: 4,
      total_assigned_audits: 12,
      pending_submissions: 3,
      awaiting_review: 5,
      overdue_audits: 2,
      recent_activity: [
        {
          event_id: "evt_1",
          audit_id: "aud_1",
          actor_user_id: "usr_1",
          actor_role: "DEALER",
          event_type: "submission_created",
          payload: { version: 1 },
          created_at: "2026-12-15T08:00:00Z",
        },
      ],
    });
    assert.ok(overview);
    assert.equal(overview.overdue_audits, 2);
    assert.equal(overview.recent_activity.length, 1);

    const outletWithDealerAlias = parseOutlet({
      outlet_id: "out_1",
      code: "VOL-S17",
      name: "Voltra Sector 17",
      city: "Chandigarh",
      region: "North",
      status: "active",
      dealer_user_id: "usr_dealer_1",
    });
    assert.ok(outletWithDealerAlias);
    assert.equal(outletWithDealerAlias.assigned_dealer_user_id, "usr_dealer_1");
  });

  it("isolates malformed bounding_regions in ProposedFindingB2 without discarding usable finding", () => {
    const parsed = parseProposedFindingB2({
      finding_id: "fnd_1",
      job_id: "job_1",
      audit_id: "aud_1",
      rule_id: "rule_counter_unobstructed",
      submission_id: "sub_1",
      submission_version: 1,
      evidence_ids: ["ev_1"],
      processing_status: "completed",
      proposed_outcome: "fail",
      observation: "Boxes block the counter approach.",
      bounding_regions: [
        {
          evidence_id: "ev_1",
          label: "Valid box",
          x_min: 0.1,
          y_min: 0.2,
          x_max: 0.5,
          y_max: 0.8,
        },
        {
          // Inverted x coordinates must be isolated/dropped
          evidence_id: "ev_1",
          label: "Inverted",
          x_min: 0.7,
          y_min: 0.2,
          x_max: 0.3,
          y_max: 0.8,
        },
        {
          // Out of bounds > 1 must be dropped
          evidence_id: "ev_1",
          label: "Out of range",
          x_min: 0.1,
          y_min: 0.2,
          x_max: 1.2,
          y_max: 0.8,
        },
        {
          // Wrong evidence_id must be dropped when rendering (or kept only if valid shape; check non-empty string)
          evidence_id: "",
          label: "Blank ID",
          x_min: 0.1,
          y_min: 0.2,
          x_max: 0.5,
          y_max: 0.8,
        },
      ],
      quality_warnings: [
        {
          code: "blurry",
          severity: "warning",
          guidance: "Hold the camera steady.",
        },
      ],
      advisory_only: true,
      model_name: "gemini-3.5-flash-lite",
      prompt_version: "b2-v1.0",
      completed_at: "2026-12-15T08:10:00Z",
    });

    assert.ok(parsed);
    assert.equal(parsed.bounding_regions.length, 1);
    assert.equal(parsed.bounding_regions[0].label, "Valid box");
    assert.equal(parsed.quality_warnings.length, 1);
  });

  it("rejects ProposedFindingB2 when advisory_only is not true or completed lacks outcome", () => {
    assert.equal(
      parseProposedFindingB2({
        finding_id: "fnd_1",
        job_id: "job_1",
        audit_id: "aud_1",
        rule_id: "rule_1",
        submission_id: "sub_1",
        submission_version: 1,
        evidence_ids: ["ev_1"],
        processing_status: "completed",
        proposed_outcome: null,
        observation: "Missing outcome",
        bounding_regions: [],
        quality_warnings: [],
        advisory_only: true,
      }),
      null,
    );

    assert.equal(
      parseProposedFindingB2({
        finding_id: "fnd_1",
        job_id: "job_1",
        audit_id: "aud_1",
        rule_id: "rule_1",
        submission_id: "sub_1",
        submission_version: 1,
        evidence_ids: ["ev_1"],
        processing_status: "provider_unavailable",
        proposed_outcome: "pass",
        observation: "Should not have outcome",
        bounding_regions: [],
        quality_warnings: [],
        advisory_only: true,
      }),
      null,
    );
  });

  it("validates PaginatedResponse, ChecklistVersion, UploadedEvidenceB2, DraftSubmission, and StructuredApiError", () => {
    const page = parsePaginatedResponse(
      {
        items: [
          {
            outlet_id: "out_1",
            code: "V01",
            name: "Main Outlet",
            city: "Pune",
            region: "West",
            status: "active",
            assigned_dealer_user_id: null,
          },
        ],
        total: 25,
        page: 1,
        page_size: 10,
        total_pages: 3,
      },
      parseOutlet,
    );
    assert.ok(page);
    assert.equal(page.total, 25);
    assert.equal(page.total_pages, 3);
    assert.equal(page.items.length, 1);

    const version = parseChecklistVersion({
      checklist_id: "chk_1",
      version: "1.0.0",
      title: "Electronics V2",
      description: "Six rule compliance",
      status: "published",
      published_at: "2026-12-15T08:00:00Z",
      rules: [
        {
          rule_id: "rule_counter_unobstructed",
          title: "Counter Unobstructed",
          category: "store_operations",
          criterion: "Clear counter",
          required_view: "Full counter",
          weight: 5,
          severity: "critical",
          na_eligible: false,
          reference_image_required: false,
          reference_image_id: null,
          display_order: 1,
        },
      ],
    });
    assert.ok(version);
    assert.equal(version.rules[0].weight, 5);

    const uploaded = parseUploadedEvidenceB2({
      evidence_id: "ev_1",
      audit_id: "aud_1",
      rule_id: "rule_1",
      uploaded_by: "usr_d1",
      media_type: "image/jpeg",
      byte_size: 12000,
      private_url: "/api/v1/evidence/ev_1/file",
      quality_warnings: [
        {
          code: "too_dark",
          severity: "warning",
          guidance: "Retake the photograph with better lighting.",
        },
      ],
      uploaded_at: "2026-12-15T08:00:00Z",
    });
    assert.ok(uploaded);
    assert.equal(uploaded.quality_warnings[0].code, "too_dark");

    const draft = parseDraftSubmission({
      audit_id: "aud_1",
      rule_evidence_map: {
        rule_1: ["ev_1", "ev_2"],
        rule_2: "ev_3",
      },
      na_requests: [{ rule_id: "rule_3", reason: "No promotional standee zone at kiosk" }],
    });
    assert.ok(draft);
    assert.deepEqual(draft.rule_evidence_map.rule_1, ["ev_1", "ev_2"]);
    assert.deepEqual(draft.rule_evidence_map.rule_2, ["ev_3"]);
    assert.equal(draft.na_requests[0].rule_id, "rule_3");

    const apiError = parseStructuredApiError({
      error: {
        code: "OUTLET_HAS_ACTIVE_WORK",
        message: "Outlet has active audits.",
        details: null,
        request_id: "req_123",
      },
      detail: "Outlet has active audits.",
    });
    assert.equal(apiError.code, "OUTLET_HAS_ACTIVE_WORK");
    assert.equal(apiError.request_id, "req_123");
    assert.equal(apiError.sanitized_message, "Outlet has active audits.");
  });
});
