import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, it } from "node:test";
import {
  formatScoreOrDash,
  formatStrongEtag,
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
  parseChecklistVersionDiff,
  parseCorrectiveTaskList,
  parseNotificationsList,
  parsePrivacyClearanceStatus,
  parseReportSnapshot,
  parseReportSnapshotList,
  parseReuseCandidate,
  parseSimulateScoreResponse,
  parseStrongEtagRevision,
  parseSupersedeAuditResponse,
  parseTaskDecisionReceipt,
  parseUploadBatch,
  parseUploadIntent,
  parseVisionFindingV3Meta,
} from "../src/lib/contracts-b3";
import {
  getPrivacyDispositionLabel,
  isJobRetryEligible,
  isValidIstDateString,
  resolveNotificationHref,
  sortAuditorQueue,
  sortCorrectiveTasks,
} from "../src/lib/audit-b3-helpers";
import type { AuditSummaryDto } from "../src/lib/contracts-b2";

const repoExamplesDir = path.resolve(
  __dirname,
  "..",
  "..",
  "..",
  "..",
  "contracts",
  "batch-3",
  "examples",
);

function loadExample(name: string): unknown {
  return JSON.parse(readFileSync(path.join(repoExamplesDir, name), "utf8")) as unknown;
}

describe("Batch 3 strict runtime contracts & canonical examples", () => {
  it("parses strong ETags strictly and rejects weak or malformed tags", () => {
    assert.equal(formatStrongEtag(7), '"7"');
    assert.equal(parseStrongEtagRevision('"7"'), 7);
    assert.equal(parseStrongEtagRevision('W/"7"'), null);
    assert.equal(parseStrongEtagRevision('w/"7"'), null);
    assert.equal(parseStrongEtagRevision("7"), null);
    assert.equal(parseStrongEtagRevision('"0"'), null);
    assert.equal(parseStrongEtagRevision('"rev_7"'), null);
    assert.throws(() => formatStrongEtag(0));
  });

  it("parses canonical checklist import preview example (5 groups / 26 focus areas / 54 questions / 2 unresolved)", () => {
    const raw = loadExample("checklist-import-preview.json");
    const parsed = parseChecklistImportPreview(raw);
    assert.ok(parsed);
    assert.equal(parsed.group_count, 5);
    assert.equal(parsed.focus_area_count, 26);
    assert.equal(parsed.question_count, 54);
    assert.equal(parsed.unresolved_answer_type_count, 2);
    assert.equal(parsed.rules[1]?.source_question_id, "1.10");
    assert.equal(parsed.rules[1]?.answer_type_status, "needs_human_confirmation");
  });

  it("parses runtime checklist import preview, diff, and rejects malformed rows", () => {
    const diff = parseChecklistVersionDiff({
      checklist_id: "chk_demo_v3",
      base_version: "1.0.0",
      target_version: "1.1.0",
      added_count: 1,
      removed_count: 0,
      modified_count: 1,
      items: [
        { rule_id: "r_new", change_type: "added", changed_fields: [] },
        { rule_id: "r_sign", change_type: "modified", changed_fields: ["weight"] },
      ],
    });
    assert.ok(diff);
    assert.equal(diff.items.length, 2);
    assert.equal(parseChecklistVersionDiff({ checklist_id: "x" }), null);
  });

  it("parses capture plan, upload batch, upload intent, and reuse candidates", () => {
    const plan = parseCapturePlan({
      audit_id: "aud_demo_01",
      lifecycle_version: "v3",
      revision: 3,
      consent_status: "absent",
      rules: [
        {
          rule_id: "r_sign",
          title: "Primary Signage",
          criterion: "Sign lit and unobstructed",
          required_view: "Frontage wide shot",
          focus_area_title: "Exterior Branding",
          source_question_id: "1.1",
          verification_mode: "visual_only",
          weight: 20,
          severity: "critical",
          view_slots: [
            {
              view_slot_id: "slot_1",
              rule_id: "r_sign",
              slot_label: "Frontage",
              required_count: 1,
              display_order: 1,
              reuse_group: "ext_front",
              linked_evidence_ids: [],
            },
          ],
        },
      ],
    });
    assert.ok(plan);
    assert.equal(plan.consent_status, "absent");
    assert.equal(plan.rules[0]?.view_slots.length, 1);

    const batch = parseUploadBatch({
      batch_id: "bat_01",
      audit_id: "aud_demo_01",
      purpose: "submission",
      status: "open",
      max_images: 20,
      committed_count: 19,
      revision: 4,
      created_at: "2026-12-23T06:00:00Z",
      intent_ids: ["int_01"],
    });
    assert.ok(batch);
    assert.equal(batch.committed_count, 19);

    const intentLocal = parseUploadIntent(loadExample("upload-intent-local.json"));
    assert.ok(intentLocal);
    assert.equal(intentLocal.upload_mode, "local_multipart");
    assert.equal(intentLocal.upload_url, null);

    const intentDirect = parseUploadIntent(loadExample("upload-intent.json"));
    assert.ok(intentDirect);
    assert.equal(intentDirect.upload_mode, "direct_put");
    assert.ok(intentDirect.upload_url);

    const reuse = parseReuseCandidate({
      candidate_id: "rc_1",
      audit_id: "aud_demo_01",
      rule_id: "r_sign",
      evidence_id: "ev_2",
      matched_evidence_id: "ev_1",
      same_outlet: true,
      method: "dhash",
      hamming_distance: 2,
      disposition: "pending_review",
      reviewed_by: null,
      disposition_note: null,
    });
    assert.ok(reuse);
    assert.equal(reuse.hamming_distance, 2);
  });

  it("parses canonical approval preview & guards against pending-as-pass backend bug", () => {
    const completePreview = parseApprovalPreview(loadExample("approval-preview.json"));
    assert.ok(completePreview);
    assert.equal(completePreview.ready_for_approval, true);
    assert.equal(completePreview.score_preview.original_score_display, "65.0");
    assert.equal(completePreview.score_preview.original_grade, "Needs improvement");
    assert.equal(completePreview.has_undecided_items, false);

    // Simulate PR #23 backend bug in services/corrections.py:134 where pending rule gets scored as pass
    const buggyRuntimePreview = parseApprovalPreview({
      audit_id: "aud_demo_01",
      lifecycle_version: "v3",
      revision: 7,
      ready_for_approval: false,
      blocking_reasons: ["Rule 'r_labels' lacks a terminal human outcome."],
      score_preview: {
        total_scorable_weight_t: 100,
        exempt_weight: 0,
        passed_weight_p: 80,
        failed_weight_f: 20,
        verified_weight_v: 0,
        coverage_numerator: 10000,
        coverage_score_display: "100.0",
        original_score_num: 8000,
        original_score_den: 100,
        original_score_display: "80.0",
        original_grade: "Good",
        current_score_num: 8000,
        current_score_den: 100,
        current_score_display: "80.0",
        current_grade: "Good",
        is_unscorable: false,
      },
      will_open_correction: true,
      open_task_count: 1,
      items: [
        {
          rule_id: "r_sign",
          title: "Sign",
          weight: 20,
          severity: "critical",
          final_outcome: "fail",
          evidence_ready: true,
          is_repeat_failure: false,
        },
        {
          rule_id: "r_labels",
          title: "Labels",
          weight: 15,
          severity: "major",
          final_outcome: null,
          evidence_ready: true,
          is_repeat_failure: false,
        },
      ],
    });
    assert.ok(buggyRuntimePreview);
    assert.equal(buggyRuntimePreview.has_undecided_items, true);
    assert.equal(buggyRuntimePreview.pending_weight, 15);
    assert.equal(buggyRuntimePreview.ready_for_approval, false);
  });

  it("parses baseline approval receipt, supersede, simulation, and task proof decision", () => {
    const receipt = parseBaselineApprovalReceipt({
      baseline_id: "bsl_01",
      audit_id: "aud_demo_01",
      status: "correction_open",
      revision: 8,
      score: {
        total_scorable_weight_t: 100,
        exempt_weight: 0,
        passed_weight_p: 65,
        failed_weight_f: 35,
        verified_weight_v: 0,
        coverage_numerator: 10000,
        coverage_score_display: "100.0",
        original_score_num: 6500,
        original_score_den: 100,
        original_score_display: "65.0",
        original_grade: "Needs improvement",
        current_score_num: 6500,
        current_score_den: 100,
        current_score_display: "65.0",
        current_grade: "Needs improvement",
        is_unscorable: false,
      },
      task_ids_created: ["task_sign", "task_labels"],
      approved_at: "2026-12-23T06:00:00Z",
    });
    assert.ok(receipt);
    assert.equal(receipt.revision, 8);
    assert.deepEqual(receipt.task_ids_created, ["task_sign", "task_labels"]);

    const sup = parseSupersedeAuditResponse({
      superseded_audit_id: "aud_zero",
      superseded_revision: 5,
      replacement_audit_id: "aud_rep_1",
      replacement_status: "assigned",
      replacement_due_at: "2026-12-30T12:00:00Z",
    });
    assert.ok(sup);
    assert.equal(sup.replacement_audit_id, "aud_rep_1");

    const sim = parseSimulateScoreResponse({
      audit_id: "aud_demo_01",
      read_only: true,
      baseline_score: {
        total_scorable_weight_t: 100,
        passed_weight_p: 65,
        failed_weight_f: 35,
        original_score_display: "65.0",
        original_grade: "Needs improvement",
        current_score_display: "65.0",
        current_grade: "Needs improvement",
      },
      simulated_score: {
        total_scorable_weight_t: 100,
        passed_weight_p: 65,
        failed_weight_f: 35,
        verified_weight_v: 20,
        original_score_display: "65.0",
        original_grade: "Needs improvement",
        current_score_display: "85.0",
        current_grade: "Good",
      },
    });
    assert.ok(sim);
    assert.equal(sim.read_only, true);
    assert.equal(sim.simulated_score.current_score_display, "85.0");
    assert.equal(parseSimulateScoreResponse({ audit_id: "a", read_only: false }), null);

    const tasks = parseCorrectiveTaskList([
      {
        task_id: "task_sign",
        audit_id: "aud_demo_01",
        baseline_id: "bsl_01",
        outlet_id: "outlet_demo_01",
        rule_id: "r_sign",
        owner_user_id: "usr_dealer_01",
        issued_by: "usr_auditor_01",
        revision: 2,
        status: "awaiting_verification",
        weight_snapshot: 20,
        severity: "critical",
        instruction: "Replace damaged sign",
        proof_requirement: "Upload clear daytime photo",
        due_at: "2026-12-30T06:00:00Z",
        verified_credit_granted: false,
        resolved_by: null,
        resolved_at: null,
        created_at: "2026-12-23T06:00:00Z",
        proof_attempts: [
          {
            proof_id: "proof_1",
            task_id: "task_sign",
            attempt_number: 1,
            submitted_by: "usr_dealer_01",
            evidence_ids: ["ev_new_1"],
            note: "Installed new signage",
            status: "pending_verification",
            submitted_at: "2026-12-24T06:00:00Z",
          },
        ],
        decisions: [],
      },
    ]);
    assert.ok(tasks);
    assert.equal(tasks[0]?.proof_attempts[0]?.proof_id, "proof_1");

    const decisionReceipt = parseTaskDecisionReceipt({
      task: { ...tasks[0], revision: 3, status: "resolved", verified_credit_granted: true },
      audit_status: "correction_open",
      audit_revision: 9,
      score: {
        total_scorable_weight_t: 100,
        passed_weight_p: 65,
        failed_weight_f: 35,
        verified_weight_v: 20,
        original_score_display: "65.0",
        original_grade: "Needs improvement",
        current_score_display: "85.0",
        current_grade: "Good",
      },
    });
    assert.ok(decisionReceipt);
    assert.equal(decisionReceipt.score.current_score_display, "85.0");
  });

  it("parses analytics (including null denominators), notifications, reports, jobs, and vision v3 meta", () => {
    const emptyOverview = parseAnalyticsOverview({
      scored_audits: 0,
      average_original_score: null,
      average_current_score: null,
      open_tasks: 0,
      resolved_tasks: 0,
      overdue_tasks: 0,
    });
    assert.ok(emptyOverview);
    assert.equal(formatScoreOrDash(emptyOverview.average_original_score), "—");
    assert.equal(formatScoreOrDash("89.9"), "89.9%");

    const cats = parseAnalyticsCategories([
      { category: "critical", pass: 1, fail: 1, not_applicable: 0, repeat_fails: 0, pass_rate_pct: "50.0" },
    ]);
    assert.ok(cats);
    const trends = parseAnalyticsTrends([
      { ist_date: "2026-12-23", audit_count: 1, average_original_score: "65.0", average_current_score: "85.0" },
    ]);
    assert.ok(trends);
    const rankings = parseAnalyticsRankings({
      rankings: [
        {
          rank: 1,
          outlet_id: "o1",
          outlet_code: "DEMO-01",
          outlet_name: "Demo One",
          region: "North",
          audit_id: "aud_1",
          original_score: "65.0",
          current_score: "85.0",
          regional_average_current_score: "85.0",
        },
      ],
      regional_averages: { North: "85.0" },
    });
    assert.ok(rankings);
    const ca = parseAnalyticsCorrectiveActions({
      total_tasks: 2,
      by_status: { open: 1, in_progress: 0, awaiting_verification: 0, resolved: 1 },
      closure_rate_pct: "50.0",
    });
    assert.ok(ca);
    const dd = parseAnalyticsDrilldown([
      {
        audit_id: "aud_1",
        outlet_id: "o1",
        outlet_code: "DEMO-01",
        checklist_id: "chk_1",
        checklist_version: "1.0.0",
        approved_at: "2026-12-23T06:00:00+00:00",
        original_score: "65.0",
        current_score: "85.0",
        verified_weight_v: 20,
        audit_status: "correction_open",
      },
    ]);
    assert.ok(dd);

    const notifs = parseNotificationsList({
      items: [
        {
          notification_id: "ntf_1",
          recipient_user_id: "usr_dealer_01",
          audit_id: "aud_1",
          task_id: "task_sign",
          event_type: "proof_rejected",
          priority: "high",
          title: "Proof rejected",
          body: "Please retake photo",
          payload: { deep_link: "/tasks/task_sign" },
          read_at: null,
          created_at: "2026-12-24T06:00:00Z",
        },
      ],
      total: 1,
      unread_count: 1,
    });
    assert.ok(notifs);
    assert.equal(notifs.items[0]?.deep_link, "/tasks/task_sign");

    const rpt = parseReportSnapshot({
      report_id: "rpt_1",
      audit_id: "aud_1",
      stage: "baseline",
      audience: "dealer",
      audit_revision: 8,
      status: "ready",
      sha256_hex: "abc",
      byte_size: 4096,
      failure_code: null,
      generated_at: "2026-12-23T06:01:00Z",
      created_at: "2026-12-23T06:00:59Z",
      download_url: "/api/v1/reports/rpt_1/download",
    });
    assert.ok(rpt);
    assert.ok(parseReportSnapshotList([rpt]));

    const jobs = parseAnalysisJobV3List([
      {
        job_id: "job_1",
        submission_id: "sub_1",
        submission_version: 1,
        audit_id: "aud_1",
        rule_id: "r_sign",
        status: "provider_unavailable",
        attempt_count: 1,
        max_attempts: 3,
        error_code: "timeout",
        retryable: true,
        job_purpose: "correction_comparison",
        verification_mode: "visual_only",
        proof_id: "proof_1",
        privacy_disposition: "cleared",
      },
    ]);
    assert.ok(jobs);
    assert.equal(jobs[0]?.job_purpose, "correction_comparison");

    const visionMeta = parseVisionFindingV3Meta({
      job_purpose: "correction_comparison",
      verification_mode: "visual_only",
      proof_id: "proof_1",
      processing_status: "completed",
      proposed_outcome: "pass",
      advisory_only: true,
    });
    assert.ok(visionMeta);
    assert.equal(
      parseVisionFindingV3Meta({ processing_status: "completed", proposed_outcome: "pass", advisory_only: false }),
      null,
    );
  });

  it("sorts queues, resolves role-safe notification links, checks IST dates and job retry guards", () => {
    const baseAudit = (overrides: Partial<AuditSummaryDto>): AuditSummaryDto => ({
      audit_id: "aud_a",
      outlet_id: "o1",
      outlet_code: "D1",
      outlet_name: "Demo 1",
      outlet_city: "Pune",
      checklist_id: "c1",
      checklist_version: "1.0.0",
      checklist_title: "Checklist",
      assigned_auditor_user_id: "u1",
      assigned_auditor_name: "Auditor",
      assigned_dealer_user_id: "d1",
      assigned_dealer_name: "Dealer",
      status: "assigned",
      lifecycle_version: "v3",
      revision: 1,
      due_at: "2026-12-30T10:00:00Z",
      active_retake_due_at: null,
      is_overdue: false,
      total_rules: 6,
      ready_rules: 0,
      has_open_retake: false,
      latest_submission_version: null,
      submitted_at: null,
      reviewed_at: null,
      ...overrides,
    });
    const sortedAudits = sortAuditorQueue([
      baseAudit({ audit_id: "aud_later", status: "assigned" }),
      baseAudit({ audit_id: "aud_sub", status: "submitted" }),
      baseAudit({ audit_id: "aud_over", status: "in_review", is_overdue: true }),
    ]);
    assert.deepEqual(
      sortedAudits.map((a) => a.audit_id),
      ["aud_over", "aud_sub", "aud_later"],
    );

    const tasks = parseCorrectiveTaskList([
      {
        task_id: "t_minor",
        audit_id: "a",
        baseline_id: "b",
        outlet_id: "o",
        rule_id: "r1",
        owner_user_id: "u",
        issued_by: "au",
        revision: 1,
        status: "open",
        weight_snapshot: 15,
        severity: "minor",
        instruction: "Fix minor",
        proof_requirement: "Photo",
        due_at: "2026-12-25T10:00:00Z",
        verified_credit_granted: false,
        created_at: "2026-12-20T10:00:00Z",
      },
      {
        task_id: "t_crit",
        audit_id: "a",
        baseline_id: "b",
        outlet_id: "o",
        rule_id: "r2",
        owner_user_id: "u",
        issued_by: "au",
        revision: 1,
        status: "open",
        weight_snapshot: 20,
        severity: "critical",
        instruction: "Fix critical",
        proof_requirement: "Photo",
        due_at: "2026-12-26T10:00:00Z",
        verified_credit_granted: false,
        created_at: "2026-12-20T10:00:00Z",
      },
    ]);
    assert.ok(tasks);
    assert.deepEqual(
      sortCorrectiveTasks(tasks).map((t) => t.task_id),
      ["t_crit", "t_minor"],
    );

    assert.equal(
      resolveNotificationHref({ deep_link: "/audits/aud_1", audit_id: "aud_1", task_id: null }, "DEALER"),
      "/dealer/audits/aud_1",
    );
    assert.equal(
      resolveNotificationHref({ deep_link: "/audits/aud_1", audit_id: "aud_1", task_id: null }, "AUDITOR"),
      "/auditor/audits/aud_1",
    );
    assert.equal(
      resolveNotificationHref({ deep_link: "https://evil.example/steal", audit_id: null, task_id: null }, "ADMIN"),
      null,
    );
    assert.equal(
      resolveNotificationHref({ deep_link: "//evil.example", audit_id: null, task_id: null }, "ADMIN"),
      null,
    );

    assert.equal(isValidIstDateString("2026-12-23"), true);
    assert.equal(isValidIstDateString("2026-02-30"), false);

    assert.equal(
      isJobRetryEligible({ status: "failed", verification_mode: "manual_only", privacy_disposition: "cleared" }),
      false,
    );
    assert.equal(
      isJobRetryEligible({ status: "provider_unavailable", verification_mode: "visual_only", privacy_disposition: "blocked_consent_absent" }),
      false,
    );
    assert.equal(
      isJobRetryEligible({ status: "provider_unavailable", verification_mode: "visual_only", privacy_disposition: "cleared" }),
      true,
    );
    assert.match(getPrivacyDispositionLabel("blocked_consent_withdrawn"), /withdrawn/i);
  });

  it("parses eligible_owners on approval preview and privacy clearance status DTOs", () => {
    const preview = parseApprovalPreview({
      audit_id: "aud_owners_1",
      lifecycle_version: "v3",
      revision: 3,
      ready_for_approval: true,
      blocking_reasons: [],
      score_preview: {
        total_scorable_weight_t: 20,
        exempt_weight: 0,
        passed_weight_p: 0,
        failed_weight_f: 20,
        verified_weight_v: 0,
        coverage_numerator: 2000,
        coverage_score_display: "100.0",
        original_score_num: 0,
        original_score_den: 20,
        original_score_display: "0.0",
        original_grade: "Poor",
        current_score_num: 0,
        current_score_den: 20,
        current_score_display: "0.0",
        current_grade: "Poor",
        is_unscorable: false,
      },
      will_open_correction: true,
      open_task_count: 1,
      pending_weight: 0,
      eligible_owners: [
        { user_id: "usr_dlr_1", full_name: "Dealer One", role: "DEALER" },
        { user_id: "usr_aud_1", full_name: "Auditor One", role: "AUDITOR" },
        { user_id: "usr_adm_1", full_name: "Admin One", role: "ADMIN" },
      ],
      items: [
        {
          rule_id: "r_1",
          title: "Fascia",
          weight: 20,
          severity: "critical",
          final_outcome: "fail",
          evidence_ready: true,
          is_repeat_failure: false,
        },
      ],
    });
    assert.ok(preview);
    // Negative assertion: AUDITOR and ADMIN entries must be rejected fail-closed!
    assert.equal(preview.eligible_owners.length, 1);
    assert.equal(preview.eligible_owners[0]?.user_id, "usr_dlr_1");
    assert.equal(preview.eligible_owners[0]?.role, "DEALER");

    const priv = parsePrivacyClearanceStatus({
      asset_type: "evidence",
      asset_id: "ev_1",
      audit_id: "aud_owners_1",
      media_url: "/api/v1/evidence/ev_1/file",
      consent_status: "granted",
      privacy_disposition: "cleared",
      clearance_decision: "clear_with_masks",
      clearance_note: "Masked plate",
      cleared_by_user_id: "usr_aud_1",
      reviewer_role: "AUDITOR",
      source_sha256_hex: "a".repeat(64),
      derived_sha256_hex: "b".repeat(64),
      exif_orientation: 1,
      width: 640,
      height: 480,
      masked_regions: [{ x_min: 0.1, y_min: 0.1, x_max: 0.5, y_max: 0.5, reason: "plate" }],
      created_at: "2026-12-24T08:00:00Z",
    });
    assert.ok(priv);
    assert.equal(priv.privacy_disposition, "cleared");
    assert.equal(priv.masked_regions.length, 1);
  });
});
