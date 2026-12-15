import assert from "node:assert/strict";
import { describe, it } from "node:test";
import type { ChecklistRuleDto } from "../src/lib/contracts-b2";
import {
  applyReplacementFailureOrCancel,
  applyReplacementSuccess,
  canAddOrReplaceImage,
  countUniqueSubmissionImages,
  evaluateSubmissionPreflight,
  isRuleEditableInAudit,
  toDealerApprovedResultAllowlist,
} from "../src/lib/submission-draft";

function makeRule(overrides: Partial<ChecklistRuleDto> = {}): ChecklistRuleDto {
  return {
    rule_id: "rule_1",
    title: "Counter Unobstructed",
    category: "store_operations",
    criterion: "Keep counter clear.",
    required_view: "Full counter.",
    weight: 1,
    severity: "critical",
    na_eligible: false,
    reference_image_required: false,
    reference_image_id: null,
    reference_image_url: null,
    display_order: 1,
    latest_evidence_id: null,
    ...overrides,
  };
}

describe("Dealer submission draft, 20-image cap, N/A, and retake guards", () => {
  it("enforces 20 unique image limit while allowing replacement at 20/20 capacity", () => {
    const map20: Record<string, string[]> = {};
    for (let i = 1; i <= 20; i++) {
      map20[`rule_${i}`] = [`ev_${i}`];
    }

    assert.equal(
      countUniqueSubmissionImages({
        ruleEvidenceMap: map20,
        pendingNewCount: 0,
      }),
      20,
    );

    // Adding a 21st new image must fail
    const add21 = canAddOrReplaceImage({
      ruleEvidenceMap: map20,
      pendingNewCount: 0,
      replacingEvidenceId: null,
    });
    assert.equal(add21.allowed, false);

    // Adding while a 20th is currently pending upload (19 committed + 1 pending = 20) also blocks 21st
    const map19: Record<string, string[]> = {};
    for (let i = 1; i <= 19; i++) {
      map19[`rule_${i}`] = [`ev_${i}`];
    }
    const addWithPending = canAddOrReplaceImage({
      ruleEvidenceMap: map19,
      pendingNewCount: 1,
      replacingEvidenceId: null,
    });
    assert.equal(addWithPending.allowed, false);

    // Replacing an existing image at 20/20 capacity is allowed
    const replaceAt20 = canAddOrReplaceImage({
      ruleEvidenceMap: map20,
      pendingNewCount: 0,
      replacingEvidenceId: "ev_5",
    });
    assert.equal(replaceAt20.allowed, true);
  });

  it("preserves prior valid evidence ID on failed or cancelled replacement and swaps cleanly on success", () => {
    const map: Record<string, string[]> = {
      rule_1: ["ev_old", "ev_keep"],
    };

    const afterCancel = applyReplacementFailureOrCancel(map, "rule_1", "ev_old");
    assert.deepEqual(afterCancel.rule_1, ["ev_old", "ev_keep"]);

    const afterSuccess = applyReplacementSuccess(
      map,
      "rule_1",
      "ev_old",
      "ev_new",
    );
    assert.deepEqual(afterSuccess.rule_1, ["ev_new", "ev_keep"]);
  });

  it("validates N/A eligibility, blank explanation, conflicting evidence, and pending operations in preflight", () => {
    const rules = [
      makeRule({ rule_id: "rule_1", na_eligible: false }),
      makeRule({ rule_id: "rule_2", na_eligible: true, title: "Promo Standee" }),
    ];

    // Conflict: both evidence and N/A on rule_2
    const conflict = evaluateSubmissionPreflight({
      auditStatus: "in_progress",
      rules,
      ruleEvidenceMap: { rule_1: ["ev_1"], rule_2: ["ev_2"] },
      naRequests: [{ rule_id: "rule_2", reason: "No promo zone" }],
      openRetakeRuleIds: [],
      pendingUploadsCount: 0,
      isSavingDraft: false,
    });
    assert.equal(conflict.ready, false);
    assert.ok(conflict.issues.some((i) => i.ruleId === "rule_2"));

    // Blank N/A explanation on eligible rule
    const blankNa = evaluateSubmissionPreflight({
      auditStatus: "in_progress",
      rules,
      ruleEvidenceMap: { rule_1: ["ev_1"] },
      naRequests: [{ rule_id: "rule_2", reason: "   " }],
      openRetakeRuleIds: [],
      pendingUploadsCount: 0,
      isSavingDraft: false,
    });
    assert.equal(blankNa.ready, false);

    // Valid N/A + evidence
    const valid = evaluateSubmissionPreflight({
      auditStatus: "in_progress",
      rules,
      ruleEvidenceMap: { rule_1: ["ev_1"] },
      naRequests: [{ rule_id: "rule_2", reason: "Kiosk layout has no standee floor space." }],
      openRetakeRuleIds: [],
      pendingUploadsCount: 0,
      isSavingDraft: false,
    });
    assert.equal(valid.ready, true);
    assert.equal(valid.readyRulesCount, 2);

    // Blocked while upload or draft save in flight
    const busy = evaluateSubmissionPreflight({
      auditStatus: "in_progress",
      rules,
      ruleEvidenceMap: { rule_1: ["ev_1"] },
      naRequests: [{ rule_id: "rule_2", reason: "No standee." }],
      openRetakeRuleIds: [],
      pendingUploadsCount: 1,
      isSavingDraft: false,
    });
    assert.equal(busy.ready, false);
  });

  it("restricts retake edits strictly to open retake target rules and redacts dealer outcomes before review_completed", () => {
    assert.equal(isRuleEditableInAudit("assigned", "rule_1", []), true);
    assert.equal(isRuleEditableInAudit("submitted", "rule_1", []), false);
    assert.equal(
      isRuleEditableInAudit("retake_requested", "rule_1", ["rule_2"]),
      false,
    );
    assert.equal(
      isRuleEditableInAudit("retake_requested", "rule_2", ["rule_2"]),
      true,
    );

    assert.equal(
      toDealerApprovedResultAllowlist("in_review", [
        {
          decision_id: "dec_1",
          audit_id: "aud_1",
          rule_id: "rule_1",
          submission_id: "sub_1",
          submission_version: 1,
          finding_id: "fnd_1",
          decision_type: "override_ai",
          final_outcome: "fail",
          reason: "Blocked",
          linked_evidence_ids: ["ev_1"],
          decided_by: "usr_a1",
          decided_by_name: "Auditor",
          decided_at: "2026-12-15T10:00:00Z",
          is_current: true,
        },
      ]).length,
      0,
    );

    const visible = toDealerApprovedResultAllowlist("review_completed", [
      {
        decision_id: "dec_1",
        audit_id: "aud_1",
        rule_id: "rule_1",
        submission_id: "sub_1",
        submission_version: 1,
        finding_id: "fnd_1",
        decision_type: "confirm_ai",
        final_outcome: "pass",
        reason: "Verified unobstructed.",
        linked_evidence_ids: ["ev_1"],
        decided_by: "usr_a1",
        decided_by_name: "Auditor",
        decided_at: "2026-12-15T10:00:00Z",
        is_current: true,
      },
    ]);
    assert.equal(visible.length, 1);
    assert.equal(visible[0].final_outcome, "pass");
    assert.equal("finding_id" in visible[0], false);
  });
});
