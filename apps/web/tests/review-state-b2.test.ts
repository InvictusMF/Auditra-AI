import assert from "node:assert/strict";
import { describe, it } from "node:test";
import type { ProposedFindingB2Dto } from "../src/lib/contracts-b2";
import {
  canCompleteAuditReview,
  doesFindingB2MatchContext,
  getAllowedDecisionModes,
  isTerminalFindingStatus,
  shouldContinueFindingPoll,
} from "../src/lib/review-state-b2";

function makeFindingB2(
  overrides: Partial<ProposedFindingB2Dto> = {},
): ProposedFindingB2Dto {
  return {
    finding_id: "fnd_1",
    job_id: "job_1",
    audit_id: "aud_1",
    rule_id: "rule_1",
    submission_id: "sub_2",
    submission_version: 2,
    evidence_ids: ["ev_2"],
    processing_status: "completed",
    proposed_outcome: "fail",
    observation: "Boxes block counter.",
    bounding_regions: [],
    quality_warnings: [],
    advisory_only: true,
    model_name: "gemini-3.5-flash-lite",
    prompt_version: "b2-v1.0",
    completed_at: "2026-12-15T10:00:00Z",
    ...overrides,
  };
}

describe("Batch 2 auditor finding context matching and human decision rules", () => {
  it("rejects findings from stale submission versions, wrong job_id, or non-active evidence IDs", () => {
    const activeContext = {
      auditId: "aud_1",
      ruleId: "rule_1",
      submissionId: "sub_2",
      submissionVersion: 2,
      jobId: "job_2",
      evidenceIds: ["ev_2"],
    };

    assert.equal(
      doesFindingB2MatchContext(
        makeFindingB2({ job_id: "job_2" }),
        activeContext,
      ),
      true,
    );

    // Older submission version (retake carry-forward guard) must be rejected
    assert.equal(
      doesFindingB2MatchContext(
        makeFindingB2({
          job_id: "job_2",
          submission_id: "sub_1",
          submission_version: 1,
        }),
        activeContext,
      ),
      false,
    );

    // Mismatched job_id rejected
    assert.equal(
      doesFindingB2MatchContext(
        makeFindingB2({ job_id: "job_1" }),
        activeContext,
      ),
      false,
    );

    // Finding referencing an old evidence_id not in current submission rejected
    assert.equal(
      doesFindingB2MatchContext(
        makeFindingB2({ job_id: "job_2", evidence_ids: ["ev_old"] }),
        activeContext,
      ),
      false,
    );
  });

  it("gates confirm/override vs manual decision vs N/A and requires terminal decisions for complete-review", () => {
    const completedFail = getAllowedDecisionModes({
      auditStatus: "in_review",
      finding: makeFindingB2({
        processing_status: "completed",
        proposed_outcome: "fail",
      }),
      hasCurrentEvidence: true,
      hasPendingNa: false,
    });
    assert.equal(completedFail.canConfirmAi, true);
    assert.equal(completedFail.canOverrideAi, true);
    assert.equal(completedFail.canManualDecision, false);

    // Provider unavailable still permits manual pass/fail and retake
    const unavailable = getAllowedDecisionModes({
      auditStatus: "in_review",
      finding: makeFindingB2({
        processing_status: "provider_unavailable",
        proposed_outcome: null,
      }),
      hasCurrentEvidence: true,
      hasPendingNa: false,
    });
    assert.equal(unavailable.canConfirmAi, false);
    assert.equal(unavailable.canOverrideAi, false);
    assert.equal(unavailable.canManualDecision, true);
    assert.equal(unavailable.canRequestRetake, true);

    // Insufficient evidence permits manual decision + retake, not confirm_ai
    const insuff = getAllowedDecisionModes({
      auditStatus: "submitted",
      finding: makeFindingB2({
        processing_status: "completed",
        proposed_outcome: "insufficient_evidence",
      }),
      hasCurrentEvidence: true,
      hasPendingNa: false,
    });
    assert.equal(insuff.canConfirmAi, false);
    assert.equal(insuff.canManualDecision, true);

    // Rejected N/A still allows Request Retake even with zero uploaded evidence
    const rejectedNa = getAllowedDecisionModes({
      auditStatus: "in_review",
      finding: null,
      hasCurrentEvidence: false,
      hasPendingNa: false,
      hasRejectedNa: true,
    });
    assert.equal(rejectedNa.canAcceptNa, false);
    assert.equal(rejectedNa.canRequestRetake, true);

    // Complete review requires all rules decided with non-null terminal outcomes and zero open retakes
    assert.equal(
      canCompleteAuditReview([
        { ruleId: "r1", finalOutcome: "pass", hasOpenRetake: false },
        { ruleId: "r2", finalOutcome: null, hasOpenRetake: false },
      ]).allowed,
      false,
    );
    assert.equal(
      canCompleteAuditReview([
        { ruleId: "r1", finalOutcome: "pass", hasOpenRetake: true },
      ]).allowed,
      false,
    );
    assert.equal(
      canCompleteAuditReview([
        { ruleId: "r1", finalOutcome: "pass", hasOpenRetake: false },
        { ruleId: "r2", finalOutcome: "not_applicable", hasOpenRetake: false },
      ]).allowed,
      true,
    );
  });

  it("keeps polling across pending/processing ticks and stops on terminal states or cycle cap", () => {
    assert.equal(isTerminalFindingStatus("completed"), true);
    assert.equal(isTerminalFindingStatus("provider_unavailable"), true);
    assert.equal(isTerminalFindingStatus("pending"), false);
    assert.equal(isTerminalFindingStatus("processing"), false);

    assert.equal(
      shouldContinueFindingPoll({
        hasActiveRule: true,
        accessRevoked: false,
        effectiveStatus: "pending",
        pollTick: 0,
        maxPollCycles: 20,
      }),
      true,
    );
    assert.equal(
      shouldContinueFindingPoll({
        hasActiveRule: true,
        accessRevoked: false,
        effectiveStatus: "processing",
        pollTick: 5,
        maxPollCycles: 20,
      }),
      true,
    );
    assert.equal(
      shouldContinueFindingPoll({
        hasActiveRule: true,
        accessRevoked: false,
        effectiveStatus: "processing",
        pollTick: 20,
        maxPollCycles: 20,
      }),
      false,
    );
    assert.equal(
      shouldContinueFindingPoll({
        hasActiveRule: true,
        accessRevoked: false,
        effectiveStatus: "completed",
        pollTick: 1,
        maxPollCycles: 20,
      }),
      false,
    );
    assert.equal(
      shouldContinueFindingPoll({
        hasActiveRule: true,
        accessRevoked: true,
        effectiveStatus: "pending",
        pollTick: 1,
        maxPollCycles: 20,
      }),
      false,
    );
  });
});
