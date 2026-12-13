import assert from "node:assert/strict";
import { describe, it } from "node:test";
import {
  BATCH_1_AUDIT_ID,
  BATCH_1_OUTLET_ID,
  BATCH_1_RULE_ID,
  type AssignedAudit,
  type AuditRule,
  type ProposedFinding,
} from "../src/lib/audit-types";
import {
  applyAuditFailure,
  applyAuthoritativeAudit,
  applyEvidenceImageOutcome,
  applyFindingOutcome,
  beginReviewCheck,
  createInitialAuditReviewState,
} from "../src/lib/review-state";

function makeAudit(latestEvidenceId: string | null): {
  audit: AssignedAudit;
  rule: AuditRule;
} {
  const rule: AuditRule = {
    rule_id: BATCH_1_RULE_ID,
    title: "Counter Unobstructed",
    criterion: "Clear counter and approach.",
    required_view: "Full checkout counter and customer approach.",
    evidence_required: true,
    latest_evidence_id: latestEvidenceId,
  };
  return {
    audit: {
      audit_id: BATCH_1_AUDIT_ID,
      company: { company_id: "comp_voltra", name: "Voltra Electronics Retail" },
      outlet: {
        outlet_id: BATCH_1_OUTLET_ID,
        name: "Voltra Electronics - Sector 17 Flagship",
        city: "Chandigarh",
      },
      checklist: { checklist_id: "chk_retail_compliance", version: "1.0.0" },
      assigned_auditor: { user_id: "usr_auditor_01", display_name: "Rohan Kulkarni" },
      status: "assigned",
      due_at: "2026-12-18T18:00:00Z",
      rules: [rule],
    },
    rule,
  };
}

function makeFinding(overrides: Partial<ProposedFinding> = {}): ProposedFinding {
  return {
    finding_id: "fnd_a",
    audit_id: BATCH_1_AUDIT_ID,
    rule_id: BATCH_1_RULE_ID,
    evidence_id: "ev_A",
    processing_status: "completed",
    proposed_outcome: "fail",
    observation: "Stacked boxes visible near counter A.",
    advisory_only: true,
    ...overrides,
  };
}

describe("Auditor review state & critical race-condition protections", () => {
  it("handles empty state when latest_evidence_id is null", () => {
    let state = createInitialAuditReviewState();
    state = beginReviewCheck(state, 1);
    const { audit, rule } = makeAudit(null);
    const transition = applyAuthoritativeAudit(state, {
      requestGeneration: 1,
      audit,
      rule,
      checkedAt: "10:00:00",
    });

    assert.equal(transition.shouldFetchEvidence, false);
    assert.equal(transition.nextState.phase, "no_evidence");
    assert.equal(transition.nextState.evidenceId, null);
  });

  it("prevents late finding A and late image A from overwriting evidence B (two successive uploads)", () => {
    let state = createInitialAuditReviewState();

    // Generation 1: Audit has ev_A
    state = beginReviewCheck(state, 1);
    const auditA = makeAudit("ev_A");
    const stepA = applyAuthoritativeAudit(state, {
      requestGeneration: 1,
      audit: auditA.audit,
      rule: auditA.rule,
      checkedAt: "10:00:01",
    });
    state = stepA.nextState;
    assert.equal(state.evidenceId, "ev_A");

    const imgA = applyEvidenceImageOutcome(state, {
      requestGeneration: 1,
      expectedEvidenceId: "ev_A",
      result: {
        kind: "ok",
        httpStatus: 200,
        payload: { objectUrl: "blob:ev_A", contentType: "image/jpeg" },
      },
    });
    state = imgA.nextState;

    // Generation 2: Dealer uploads ev_B and auditor rechecks BEFORE finding A resolves.
    state = beginReviewCheck(state, 2);
    const auditB = makeAudit("ev_B");
    const stepB = applyAuthoritativeAudit(state, {
      requestGeneration: 2,
      audit: auditB.audit,
      rule: auditB.rule,
      checkedAt: "10:00:05",
    });
    state = stepB.nextState;

    // Previous ev_A object URL is marked for revocation and incompatible finding is cleared.
    assert.equal(stepB.revokedObjectUrl, "blob:ev_A");
    assert.equal(state.evidenceId, "ev_B");
    assert.equal(state.image.status, "loading");
    assert.equal(state.finding.status, "loading");

    // Evidence B image and finding B arrive.
    const imgB = applyEvidenceImageOutcome(state, {
      requestGeneration: 2,
      expectedEvidenceId: "ev_B",
      result: {
        kind: "ok",
        httpStatus: 200,
        payload: { objectUrl: "blob:ev_B", contentType: "image/jpeg" },
      },
    });
    state = imgB.nextState;

    state = applyFindingOutcome(state, {
      requestGeneration: 2,
      auditId: BATCH_1_AUDIT_ID,
      ruleId: BATCH_1_RULE_ID,
      expectedEvidenceId: "ev_B",
      result: {
        kind: "ok",
        httpStatus: 200,
        payload: makeFinding({
          finding_id: "fnd_b",
          evidence_id: "ev_B",
          proposed_outcome: "pass",
          observation: "Counter and customer approach path are unobstructed.",
        }),
      },
    });

    // Now delayed finding A (gen 1) and delayed image A (gen 1) finally resolve.
    const afterLateFindingA = applyFindingOutcome(state, {
      requestGeneration: 1,
      auditId: BATCH_1_AUDIT_ID,
      ruleId: BATCH_1_RULE_ID,
      expectedEvidenceId: "ev_A",
      result: {
        kind: "ok",
        httpStatus: 200,
        payload: makeFinding({
          finding_id: "fnd_a",
          evidence_id: "ev_A",
          proposed_outcome: "fail",
        }),
      },
    });
    assert.equal(afterLateFindingA, state);

    const afterLateImageA = applyEvidenceImageOutcome(state, {
      requestGeneration: 1,
      expectedEvidenceId: "ev_A",
      result: {
        kind: "ok",
        httpStatus: 200,
        payload: { objectUrl: "blob:late_ev_A", contentType: "image/jpeg" },
      },
    });
    assert.equal(afterLateImageA.nextState, state);
    assert.equal(afterLateImageA.discardedObjectUrl, "blob:late_ev_A");

    // Stale error from gen 1 cannot overwrite gen 2 either.
    const afterLateError = applyAuditFailure(state, 1, {
      message: "Stale timeout",
      detail: null,
    });
    assert.equal(afterLateError, state);

    assert.equal(state.evidenceId, "ev_B");
    assert.equal(state.image.status, "loaded");
    if (state.image.status === "loaded") {
      assert.equal(state.image.objectUrl, "blob:ev_B");
    }
    assert.equal(state.finding.status, "ready");
    if (state.finding.status === "ready") {
      assert.equal(state.finding.finding.finding_id, "fnd_b");
      assert.equal(state.finding.finding.evidence_id, "ev_B");
      assert.equal(state.finding.finding.proposed_outcome, "pass");
    }
  });

  it("refuses to render finding A beside photo B even if backend returns stale finding A on current generation", () => {
    let state = createInitialAuditReviewState();
    state = beginReviewCheck(state, 1);
    const auditB = makeAudit("ev_B");
    state = applyAuthoritativeAudit(state, {
      requestGeneration: 1,
      audit: auditB.audit,
      rule: auditB.rule,
      checkedAt: "10:01:00",
    }).nextState;

    state = applyEvidenceImageOutcome(state, {
      requestGeneration: 1,
      expectedEvidenceId: "ev_B",
      result: {
        kind: "ok",
        httpStatus: 200,
        payload: { objectUrl: "blob:ev_B", contentType: "image/jpeg" },
      },
    }).nextState;

    state = applyFindingOutcome(state, {
      requestGeneration: 1,
      auditId: BATCH_1_AUDIT_ID,
      ruleId: BATCH_1_RULE_ID,
      expectedEvidenceId: "ev_B",
      result: {
        kind: "ok",
        httpStatus: 200,
        payload: makeFinding({
          finding_id: "fnd_a",
          evidence_id: "ev_A",
          proposed_outcome: "fail",
        }),
      },
    });

    assert.equal(state.image.status, "loaded");
    assert.equal(state.finding.status, "evidence_mismatch");
    if (state.finding.status === "evidence_mismatch") {
      assert.equal(state.finding.expectedEvidenceId, "ev_B");
      assert.equal(state.finding.receivedEvidenceId, "ev_A");
    }
  });

  it("preserves uploaded photograph when AI provider is unavailable or image fails independently", () => {
    let state = createInitialAuditReviewState();
    state = beginReviewCheck(state, 1);
    const auditA = makeAudit("ev_A");
    state = applyAuthoritativeAudit(state, {
      requestGeneration: 1,
      audit: auditA.audit,
      rule: auditA.rule,
      checkedAt: "10:02:00",
    }).nextState;

    state = applyEvidenceImageOutcome(state, {
      requestGeneration: 1,
      expectedEvidenceId: "ev_A",
      result: {
        kind: "ok",
        httpStatus: 200,
        payload: { objectUrl: "blob:ev_A", contentType: "image/jpeg" },
      },
    }).nextState;

    state = applyFindingOutcome(state, {
      requestGeneration: 1,
      auditId: BATCH_1_AUDIT_ID,
      ruleId: BATCH_1_RULE_ID,
      expectedEvidenceId: "ev_A",
      result: {
        kind: "ok",
        httpStatus: 200,
        payload: makeFinding({
          finding_id: "fnd_unavail",
          evidence_id: "ev_A",
          processing_status: "provider_unavailable",
          proposed_outcome: null,
          observation: "The AI service is temporarily unavailable.",
        }),
      },
    });

    assert.equal(state.image.status, "loaded");
    assert.equal(state.finding.status, "ready");
    if (state.finding.status === "ready") {
      assert.equal(state.finding.finding.processing_status, "provider_unavailable");
      assert.equal(state.finding.finding.proposed_outcome, null);
    }
  });
});
