import { randomUUID, createHash } from "node:crypto";

const MINIMAL_PDF_BYTES = Buffer.from(
  "%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n",
  "utf8",
);

const VALID_PNG_BYTES = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAIAAAD91JpzAAAADklEQVR4nGP4z8DwHwAFAAH/iZk9HQAAAABJRU5ErkJggg==",
  "base64",
);

function roundHalfUpPct(num, den) {
  if (!den || den <= 0) return null;
  const tenths = Math.floor((num * 10) / den);
  const rem = (num * 10) % den;
  const finalTenths = rem * 2 >= den ? tenths + 1 : tenths;
  return `${Math.floor(finalTenths / 10)}.${finalTenths % 10}`;
}

function gradeUnrounded(num, den) {
  if (!den || den <= 0) return null;
  if (num >= 90 * den) return "Excellent";
  if (num >= 75 * den) return "Good";
  if (num >= 60 * den) return "Needs improvement";
  return "Poor";
}

function parseStrongIfMatch(header) {
  if (!header) return null;
  const trimmed = String(header).trim();
  if (trimmed.startsWith("W/") || trimmed.startsWith("w/")) return null;
  const m = /^"(\d+)"$/.exec(trimmed);
  if (!m) return null;
  const n = Number(m[1]);
  return Number.isInteger(n) && n >= 1 ? n : null;
}

export function createBatch3State() {
  const nowIso = new Date().toISOString();
  const futureDue = new Date(Date.now() + 7 * 24 * 3600 * 1000).toISOString();

  const taskSign = {
    task_id: "task_sign",
    audit_id: "aud_b3_demo",
    baseline_id: "bsl_b3_demo",
    outlet_id: "out_test_1",
    rule_id: "r_sign",
    owner_user_id: "usr_dealer_test",
    issued_by: "usr_auditor_test",
    revision: 1,
    status: "open",
    weight_snapshot: 20,
    severity: "critical",
    instruction: "Replace damaged primary exterior signage.",
    proof_requirement: "Upload clear daytime photo of installed replacement sign.",
    due_at: futureDue,
    verified_credit_granted: false,
    resolved_by: null,
    resolved_at: null,
    created_at: nowIso,
    proof_attempts: [],
    decisions: [],
  };

  const taskLabels = {
    task_labels: true,
    task_id: "task_labels",
    audit_id: "aud_b3_demo",
    baseline_id: "bsl_b3_demo",
    outlet_id: "out_test_1",
    rule_id: "r_labels",
    owner_user_id: "usr_dealer_test",
    issued_by: "usr_auditor_test",
    revision: 1,
    status: "open",
    weight_snapshot: 15,
    severity: "major",
    instruction: "Install compliant bay price and model labels.",
    proof_requirement: "Upload straight-on legible photo of updated labels.",
    due_at: futureDue,
    verified_credit_granted: false,
    resolved_by: null,
    resolved_at: null,
    created_at: nowIso,
    proof_attempts: [],
    decisions: [],
  };

  return {
    idempotency: new Map(),
    consentByAudit: {
      aud_b3_demo: "granted",
      aud_b3_wizard: "absent",
    },
    batches: {},
    intents: {},
    links: [],
    reuseCandidates: {
      aud_b3_demo: [
        {
          candidate_id: "rc_demo_1",
          audit_id: "aud_b3_demo",
          rule_id: "r_sign",
          evidence_id: "ev_b3_sign",
          matched_evidence_id: "ev_b3_sign",
          same_outlet: true,
          method: "dhash",
          hamming_distance: 2,
          disposition: "pending_review",
          reviewed_by: null,
          disposition_note: null,
        },
      ],
    },
    tasks: {
      task_sign: taskSign,
      task_labels: taskLabels,
    },
    baselines: {
      aud_b3_demo: {
        baseline_id: "bsl_b3_demo",
        audit_id: "aud_b3_demo",
        outlet_id: "out_test_1",
        checklist_id: "chk_demo_v3",
        checklist_version: "1.0.0",
        approved_at: nowIso,
        total_t: 100,
        passed_p: 65,
        failed_f: 35,
        items: [
          { rule_id: "r_sign", weight: 20, outcome: "fail", severity: "critical" },
          { rule_id: "r_labels", weight: 15, outcome: "fail", severity: "major" },
          { rule_id: "r_demo_a", weight: 20, outcome: "pass", severity: "major" },
          { rule_id: "r_demo_b", weight: 15, outcome: "pass", severity: "minor" },
          { rule_id: "r_demo_c", weight: 15, outcome: "pass", severity: "major" },
          { rule_id: "r_demo_d", weight: 15, outcome: "pass", severity: "minor" },
        ],
      },
    },
    notifications: [
      {
        notification_id: "ntf_b3_1",
        recipient_user_id: "usr_dealer_test",
        audit_id: "aud_b3_demo",
        task_id: "task_sign",
        event_type: "baseline_approved",
        priority: "high",
        title: "Audit Baseline Approved (65.0% - Needs improvement)",
        body: "2 corrective tasks opened for audit aud_b3_demo.",
        payload: { deep_link: "/tasks/task_sign" },
        read_at: null,
        created_at: nowIso,
      },
      {
        notification_id: "ntf_b3_2",
        recipient_user_id: "usr_auditor_test",
        audit_id: "aud_b3_demo",
        task_id: "task_sign",
        event_type: "proof_submitted",
        priority: "high",
        title: "Correction Tasks Open for aud_b3_demo",
        body: "Review incoming dealer proof submissions.",
        payload: { deep_link: "/tasks/task_sign" },
        read_at: null,
        created_at: nowIso,
      },
    ],
    reports: {},
    jobs: {
      aud_b3_demo: [
        {
          job_id: "job_b3_1",
          submission_id: "sub_b3_1",
          submission_version: 1,
          audit_id: "aud_b3_demo",
          rule_id: "r_sign",
          status: "provider_unavailable",
          attempt_count: 1,
          max_attempts: 3,
          error_code: "timeout",
          retryable: true,
          job_purpose: "initial_review",
          verification_mode: "visual_only",
          proof_id: null,
          privacy_disposition: "cleared",
          created_at: nowIso,
          completed_at: nowIso,
        },
      ],
    },
    proofEvidence: {},
  };
}

export function computeB3Score(b3State, auditId, extraVerifiedTaskIds = []) {
  const bsl = b3State.baselines[auditId];
  if (!bsl) {
    return {
      total_scorable_weight_t: 0,
      exempt_weight: 0,
      passed_weight_p: 0,
      failed_weight_f: 0,
      verified_weight_v: 0,
      coverage_numerator: 0,
      coverage_score_display: null,
      original_score_num: 0,
      original_score_den: 1,
      original_score_display: null,
      original_grade: null,
      current_score_num: 0,
      current_score_den: 1,
      current_score_display: null,
      current_grade: null,
      is_unscorable: true,
    };
  }
  const extraSet = new Set(extraVerifiedTaskIds);
  const v = Object.values(b3State.tasks)
    .filter((t) => t.audit_id === auditId && (t.verified_credit_granted || extraSet.has(t.task_id)))
    .reduce((acc, t) => acc + t.weight_snapshot, 0);
  const t = bsl.total_t;
  const p = bsl.passed_p;
  const f = bsl.failed_f;
  return {
    total_scorable_weight_t: t,
    exempt_weight: 0,
    passed_weight_p: p,
    failed_weight_f: f,
    verified_weight_v: v,
    coverage_numerator: 100 * (p + f),
    coverage_score_display: roundHalfUpPct(100 * (p + f), t),
    original_score_num: 100 * p,
    original_score_den: t,
    original_score_display: roundHalfUpPct(100 * p, t),
    original_grade: gradeUnrounded(100 * p, t),
    current_score_num: 100 * (p + v),
    current_score_den: t,
    current_score_display: roundHalfUpPct(100 * (p + v), t),
    current_grade: gradeUnrounded(100 * (p + v), t),
    is_unscorable: false,
  };
}

export function seedBatch3AuditsIntoState(coreState, b3State) {
  const futureDue = new Date(Date.now() + 72 * 3600 * 1000).toISOString();
  const sixRules = [
    { rule_id: "r_sign", title: "Primary Exterior Sign", category: "branding", criterion: "Lit & readable", required_view: "Frontage wide shot", weight: 20, severity: "critical", na_eligible: false, reference_image_required: false, reference_image_id: null, reference_image_url: null, display_order: 1, latest_evidence_id: "ev_b3_sign" },
    { rule_id: "r_labels", title: "Bay Pricing Labels", category: "pricing", criterion: "Labels unobstructed", required_view: "Display close-up", weight: 15, severity: "major", na_eligible: false, reference_image_required: false, reference_image_id: null, reference_image_url: null, display_order: 2, latest_evidence_id: "ev_b3_labels" },
    { rule_id: "r_demo_a", title: "Reception Desk", category: "hospitality", criterion: "Clean & staffed", required_view: "Reception shot", weight: 20, severity: "major", na_eligible: false, reference_image_required: false, reference_image_id: null, reference_image_url: null, display_order: 3, latest_evidence_id: "ev_b3_a" },
    { rule_id: "r_demo_b", title: "Brochure Rack", category: "collateral", criterion: "Updated stock", required_view: "Rack shot", weight: 15, severity: "minor", na_eligible: true, reference_image_required: false, reference_image_id: null, reference_image_url: null, display_order: 4, latest_evidence_id: "ev_b3_b" },
    { rule_id: "r_demo_c", title: "Service Signage", category: "service", criterion: "Clear directions", required_view: "Bay entry shot", weight: 15, severity: "major", na_eligible: false, reference_image_required: false, reference_image_id: null, reference_image_url: null, display_order: 5, latest_evidence_id: "ev_b3_c" },
    { rule_id: "r_demo_d", title: "Safety Poster", category: "safety", criterion: "Mounted properly", required_view: "Wall shot", weight: 15, severity: "minor", na_eligible: true, reference_image_required: false, reference_image_id: null, reference_image_url: null, display_order: 6, latest_evidence_id: "ev_b3_d" },
  ];

  coreState.audits.aud_b3_demo = {
    audit_id: "aud_b3_demo",
    outlet_id: "out_test_1",
    checklist_id: "chk_demo_v3",
    checklist_version: "1.0.0",
    checklist_title: "Dealership v3 Compliance",
    assigned_auditor_user_id: "usr_auditor_test",
    status: "correction_open",
    lifecycle_version: "v3",
    revision: 8,
    due_at: futureDue,
    active_retake_due_at: null,
    submitted_at: new Date().toISOString(),
    reviewed_at: new Date().toISOString(),
    summary_note: "Baseline approved with two open corrective tasks.",
    rules: sixRules,
    evidence: {
      ev_b3_sign: { evidence_id: "ev_b3_sign", audit_id: "aud_b3_demo", rule_id: "r_sign", uploaded_by: "usr_dealer_test", media_type: "image/png", byte_size: VALID_PNG_BYTES.length, private_url: "/api/v1/evidence/ev_b3_sign/file", sha256_hex: createHash("sha256").update(VALID_PNG_BYTES).digest("hex"), processing_status: "completed", quality_warnings: [], uploaded_at: new Date().toISOString(), submission_id: "sub_b3_1", submission_version: 1, original_filename: "sign.png", bytes: VALID_PNG_BYTES },
    },
    draft: { audit_id: "aud_b3_demo", submission_id: null, submission_version: null, rule_evidence_map: {}, na_requests: [], updated_at: null },
    submissions: [{ submission_id: "sub_b3_1", submission_version: 1, submission_type: "initial", status: "submitted", submitted_at: new Date().toISOString(), analysis_job_ids: ["job_b3_1"], processing_status: "completed", rule_evidence_map: { r_sign: ["ev_b3_sign"] }, na_requests: [] }],
    jobs: {},
    findings: {},
    decisions: {},
    decision_history: {},
    retakes: [],
    events: [{ event_id: "evt_b3_1", audit_id: "aud_b3_demo", actor_user_id: "usr_auditor_test", actor_name: "Test Auditor One", actor_role: "AUDITOR", event_type: "baseline_approved", summary: "Approved baseline score 65.0% (Needs improvement); created 2 corrective tasks.", payload: null, created_at: new Date().toISOString() }],
  };

  coreState.audits.aud_b3_wizard = {
    audit_id: "aud_b3_wizard",
    outlet_id: "out_test_1",
    checklist_id: "chk_demo_v3",
    checklist_version: "1.0.0",
    checklist_title: "Dealership v3 Guided Capture",
    assigned_auditor_user_id: "usr_auditor_test",
    status: "in_progress",
    lifecycle_version: "v3",
    revision: 1,
    due_at: futureDue,
    active_retake_due_at: null,
    submitted_at: null,
    reviewed_at: null,
    summary_note: null,
    rules: sixRules.map((r) => ({ ...r, latest_evidence_id: null })),
    evidence: {},
    draft: { audit_id: "aud_b3_wizard", submission_id: "sub_wiz_draft", submission_version: 1, rule_evidence_map: {}, na_requests: [], updated_at: new Date().toISOString() },
    submissions: [],
    jobs: {},
    findings: {},
    decisions: {},
    decision_history: {},
    retakes: [],
    events: [],
  };

  coreState.evidenceFiles = coreState.evidenceFiles || {};
  coreState.evidenceFiles.ev_b3_sign = coreState.audits.aud_b3_demo.evidence.ev_b3_sign;
  void b3State;
}

export async function handleBatch3Route({
  req,
  res,
  pathname,
  reqUrl,
  method,
  auth,
  coreState,
  b3State,
  sendJson,
  sendError,
  readJsonBody,
}) {
  // Checklist import preview (dry run)
  if (method === "POST" && pathname === "/api/v1/admin/checklists/import/preview") {
    if (auth.account.role !== "ADMIN") {
      sendError(res, 403, "FORBIDDEN", "Admin role required.");
      return true;
    }
    sendJson(res, 200, {
      valid: true,
      source_filename: "synthetic-54q.xlsx",
      source_sha256: "a".repeat(64),
      source_fingerprint: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
      already_imported: false,
      existing_checklist_id: null,
      existing_version: null,
      group_count: 5,
      focus_area_count: 26,
      question_count: 54,
      confirmed_answer_type_count: 52,
      unresolved_answer_type_count: 2,
      row_errors: [],
      warnings: [
        { row_number: 10, column: "answer_type", code: "BLANK_ANSWER_TYPE", message: "Question '1.10' lacks an explicit answer type and must be confirmed before publish." },
        { row_number: 42, column: "answer_type", code: "BLANK_ANSWER_TYPE", message: "Question '4.2' lacks an explicit answer type and must be confirmed before publish." },
      ],
      rules: [
        { rule_id: "q_1_1", source_group_id: "G1", group_title: "Exterior", source_focus_id: "1.1", focus_area_title: "Signage", source_question_id: "1.1", stable_key: "q_1_1", title: "Primary Sign Visibility", category: "branding", criterion: "Sign visible and lit", required_view: "Frontage daytime wide", verification_mode: "visual_only", answer_type_status: "confirmed", weight: 20, severity: "critical", na_eligible: false, reference_image_required: false, display_order: 1, retake_guidance: null, subject_linkage: null },
        { rule_id: "q_1_10", source_group_id: "G1", group_title: "Exterior", source_focus_id: "1.10", focus_area_title: "Wayfinding", source_question_id: "1.10", stable_key: "q_1_10", title: "Service Wayfinding Plaque", category: "branding", criterion: "Readable plaque", required_view: "Corridor shot", verification_mode: "mixed", answer_type_status: "needs_human_confirmation", weight: 15, severity: "major", na_eligible: true, reference_image_required: false, display_order: 2, retake_guidance: null, subject_linkage: null },
      ],
    });
    return true;
  }

  // Capture plan
  const capMatch = /^\/api\/v1\/audits\/([^/]+)\/capture-plan$/.exec(pathname);
  if (method === "GET" && capMatch) {
    const aud = coreState.audits[decodeURIComponent(capMatch[1])];
    if (!aud) {
      sendError(res, 404, "NOT_FOUND", "Audit not found.");
      return true;
    }
    res.setHeader("ETag", `"${aud.revision ?? 1}"`);
    sendJson(res, 200, {
      audit_id: aud.audit_id,
      lifecycle_version: aud.lifecycle_version || "v3",
      revision: aud.revision ?? 1,
      consent_status: b3State.consentByAudit[aud.audit_id] || "absent",
      rules: (aud.rules || []).map((r) => ({
        rule_id: r.rule_id,
        title: r.title,
        criterion: r.criterion,
        required_view: r.required_view,
        focus_area_title: r.category,
        source_question_id: r.rule_id,
        verification_mode: "visual_only",
        weight: r.weight || 15,
        severity: r.severity || "major",
        view_slots: [],
      })),
    });
    return true;
  }

  // Consent
  const consentMatch = /^\/api\/v1\/audits\/([^/]+)\/consent$/.exec(pathname);
  if (method === "POST" && consentMatch) {
    const aud = coreState.audits[decodeURIComponent(consentMatch[1])];
    if (!aud || (auth.account.role !== "DEALER" && auth.account.role !== "ADMIN")) {
      sendError(res, 403, "FORBIDDEN", "Not allowed.");
      return true;
    }
    const expRev = parseStrongIfMatch(req.headers["if-match"]);
    if (expRev === null || expRev !== (aud.revision ?? 1)) {
      sendError(res, 412, "PRECONDITION_FAILED", "Audit revision mismatch.");
      return true;
    }
    const body = await readJsonBody(req);
    const decision = body?.decision === "withdrawn" ? "withdrawn" : "granted";
    b3State.consentByAudit[aud.audit_id] = decision;
    aud.revision = (aud.revision ?? 1) + 1;
    res.setHeader("ETag", `"${aud.revision}"`);
    sendJson(res, 201, {
      consent_id: `cns_${randomUUID().slice(0, 8)}`,
      audit_id: aud.audit_id,
      decision,
      consent_version: "v1.0",
      audit_revision: aud.revision,
      recorded_at: new Date().toISOString(),
    });
    return true;
  }

  // Approval preview
  const previewMatch = /^\/api\/v1\/audits\/([^/]+)\/approval-preview$/.exec(pathname);
  if (method === "GET" && previewMatch) {
    if (auth.account.role === "DEALER") {
      sendError(res, 403, "FORBIDDEN", "Dealers cannot view approval preview.");
      return true;
    }
    const aud = coreState.audits[decodeURIComponent(previewMatch[1])];
    if (!aud) {
      sendError(res, 404, "NOT_FOUND", "Audit not found.");
      return true;
    }
    res.setHeader("ETag", `"${aud.revision ?? 1}"`);
    const score = computeB3Score(b3State, aud.audit_id);
    sendJson(res, 200, {
      audit_id: aud.audit_id,
      lifecycle_version: aud.lifecycle_version || "v3",
      revision: aud.revision ?? 1,
      ready_for_approval: false,
      blocking_reasons: ["Demo baseline already approved or decisions pending."],
      score_preview: score,
      will_open_correction: true,
      open_task_count: 2,
      eligible_owners: [
        { user_id: "usr_dealer_s17", full_name: "Demo Dealer", role: "DEALER" },
        { user_id: "usr_auditor_01", full_name: "Demo Auditor", role: "AUDITOR" },
      ],
      items: (aud.rules || []).map((r) => ({
        rule_id: r.rule_id,
        title: r.title,
        weight: r.weight || 15,
        severity: r.severity || "major",
        final_outcome: null,
        evidence_ready: true,
        is_repeat_failure: false,
      })),
    });
    return true;
  }

  // Evidence privacy status & clearance (stub)
  const evPrivMatch = /^\/api\/v1\/audits\/([^/]+)\/evidence\/([^/]+)\/(privacy|privacy-clearance)$/.exec(pathname);
  if (evPrivMatch) {
    if (auth.account.role === "DEALER") {
      sendError(res, 403, "FORBIDDEN", "Dealers cannot access privacy clearance diagnostics.");
      return true;
    }
    const audId = decodeURIComponent(evPrivMatch[1]);
    const evId = decodeURIComponent(evPrivMatch[2]);
    if (evPrivMatch[3] === "privacy-clearance" && method === "POST") {
      if (auth.account.role !== "AUDITOR") {
        sendError(res, 403, "FORBIDDEN", "Only assigned auditor may clear evidence.");
        return true;
      }
      const body = await readJsonBody(req);
      const decision = body?.decision || "clear_no_mask";
      sendJson(res, 200, {
        asset_type: "evidence",
        asset_id: evId,
        audit_id: audId,
        media_url: `/api/v1/evidence/${encodeURIComponent(evId)}/file`,
        consent_status: b3State.consents?.[audId] || "granted",
        privacy_disposition: decision === "withhold_manual" ? "blocked_uncertain_masking" : "cleared",
        clearance_decision: decision,
        clearance_note: body?.reason || null,
        cleared_by_user_id: auth.account.user_id,
        reviewer_role: auth.account.role,
        source_sha256_hex: "0".repeat(64),
        derived_sha256_hex: "1".repeat(64),
        exif_orientation: 1,
        width: 800,
        height: 600,
        masked_regions: Array.isArray(body?.mask_regions) ? body.mask_regions : [],
        created_at: new Date().toISOString(),
      });
      return true;
    }
    if (evPrivMatch[3] === "privacy" && method === "GET") {
      sendJson(res, 200, {
        asset_type: "evidence",
        asset_id: evId,
        audit_id: audId,
        media_url: `/api/v1/evidence/${encodeURIComponent(evId)}/file`,
        consent_status: b3State.consents?.[audId] || "granted",
        privacy_disposition: "cleared",
        clearance_decision: "clear_no_mask",
        clearance_note: "Stub cleared",
        cleared_by_user_id: "usr_auditor_01",
        reviewer_role: "AUDITOR",
        source_sha256_hex: "0".repeat(64),
        derived_sha256_hex: "1".repeat(64),
        exif_orientation: 1,
        width: 800,
        height: 600,
        masked_regions: [],
        created_at: new Date().toISOString(),
      });
      return true;
    }
  }

  // Reference privacy status & clearance (stub)
  const refPrivMatch = /^\/api\/v1\/reference-images\/([^/]+)\/(privacy|privacy-clearance)$/.exec(pathname);
  if (refPrivMatch) {
    if (auth.account.role !== "ADMIN") {
      sendError(res, 403, "FORBIDDEN", "Only ADMIN may review reference image privacy.");
      return true;
    }
    const refId = decodeURIComponent(refPrivMatch[1]);
    if (refPrivMatch[2] === "privacy-clearance" && method === "POST") {
      const body = await readJsonBody(req);
      const decision = body?.decision || "clear_no_mask";
      sendJson(res, 200, {
        asset_type: "reference_image",
        asset_id: refId,
        audit_id: null,
        media_url: `/api/v1/reference-images/${encodeURIComponent(refId)}/file`,
        consent_status: "not_applicable",
        privacy_disposition: decision === "withhold_manual" ? "blocked_uncertain_masking" : "cleared",
        clearance_decision: decision,
        clearance_note: body?.reason || null,
        cleared_by_user_id: auth.account.user_id,
        reviewer_role: "ADMIN",
        source_sha256_hex: "2".repeat(64),
        derived_sha256_hex: "3".repeat(64),
        exif_orientation: 1,
        width: 800,
        height: 600,
        masked_regions: Array.isArray(body?.mask_regions) ? body.mask_regions : [],
        created_at: new Date().toISOString(),
      });
      return true;
    }
    if (refPrivMatch[2] === "privacy" && method === "GET") {
      sendJson(res, 200, {
        asset_type: "reference_image",
        asset_id: refId,
        audit_id: null,
        media_url: `/api/v1/reference-images/${encodeURIComponent(refId)}/file`,
        consent_status: "not_applicable",
        privacy_disposition: "cleared",
        clearance_decision: "clear_no_mask",
        clearance_note: "Stub reference cleared",
        cleared_by_user_id: "usr_admin_01",
        reviewer_role: "ADMIN",
        source_sha256_hex: "2".repeat(64),
        derived_sha256_hex: "3".repeat(64),
        exif_orientation: 1,
        width: 800,
        height: 600,
        masked_regions: [],
        created_at: new Date().toISOString(),
      });
      return true;
    }
  }

  // Reuse candidates
  const reuseMatch = /^\/api\/v1\/audits\/([^/]+)\/reuse-candidates$/.exec(pathname);
  if (method === "GET" && reuseMatch) {
    if (auth.account.role === "DEALER") {
      sendError(res, 403, "FORBIDDEN", "Forbidden.");
      return true;
    }
    sendJson(res, 200, b3State.reuseCandidates[decodeURIComponent(reuseMatch[1])] || []);
    return true;
  }

  // Simulate score (read-only: ADMIN, assigned AUDITOR, or owning DEALER post-baseline)
  const simMatch = /^\/api\/v1\/audits\/([^/]+)\/simulate-score$/.exec(pathname);
  if (method === "POST" && simMatch) {
    const audId = decodeURIComponent(simMatch[1]);
    const body = await readJsonBody(req);
    const verifiedIds = Array.isArray(body?.mark_task_ids_verified) ? body.mark_task_ids_verified : [];
    sendJson(res, 200, {
      audit_id: audId,
      read_only: true,
      baseline_score: computeB3Score(b3State, audId, []),
      simulated_score: computeB3Score(b3State, audId, verifiedIds),
    });
    return true;
  }

  // Tasks list
  if (method === "GET" && pathname === "/api/v1/tasks") {
    const auditFilter = reqUrl.searchParams.get("audit_id");
    const statusFilter = reqUrl.searchParams.get("status");
    let items = Object.values(b3State.tasks).map((t) => {
      const copy = { ...t };
      delete copy.task_labels;
      return copy;
    });
    if (auth.account.role === "DEALER") {
      items = items.filter((t) => t.owner_user_id === auth.account.user_id);
    }
    if (auditFilter) items = items.filter((t) => t.audit_id === auditFilter);
    if (statusFilter) items = items.filter((t) => t.status === statusFilter);
    sendJson(res, 200, items);
    return true;
  }

  // Task detail
  const taskMatch = /^\/api\/v1\/tasks\/([^/]+)$/.exec(pathname);
  if (method === "GET" && taskMatch) {
    const task = b3State.tasks[decodeURIComponent(taskMatch[1])];
    if (!task) {
      sendError(res, 404, "NOT_FOUND", "Task not found.");
      return true;
    }
    if (auth.account.role === "DEALER" && task.owner_user_id !== auth.account.user_id) {
      sendError(res, 403, "FORBIDDEN", "Forbidden.");
      return true;
    }
    res.setHeader("ETag", `"${task.revision}"`);
    const copy = { ...task };
    delete copy.task_labels;
    sendJson(res, 200, copy);
    return true;
  }

  // Task start
  const taskStartMatch = /^\/api\/v1\/tasks\/([^/]+)\/start$/.exec(pathname);
  if (method === "POST" && taskStartMatch) {
    const task = b3State.tasks[decodeURIComponent(taskStartMatch[1])];
    if (!task || auth.account.role !== "DEALER" || task.owner_user_id !== auth.account.user_id) {
      sendError(res, 403, "FORBIDDEN", "Only owning dealer may start task.");
      return true;
    }
    const expRev = parseStrongIfMatch(req.headers["if-match"]);
    if (expRev === null || expRev !== task.revision) {
      sendError(res, 412, "PRECONDITION_FAILED", "Task revision mismatch.");
      return true;
    }
    task.status = "in_progress";
    task.revision += 1;
    res.setHeader("ETag", `"${task.revision}"`);
    const copy = { ...task };
    delete copy.task_labels;
    sendJson(res, 200, copy);
    return true;
  }

  // Task proof-evidence upload
  const taskProofEvMatch = /^\/api\/v1\/tasks\/([^/]+)\/proof-evidence$/.exec(pathname);
  if (method === "POST" && taskProofEvMatch) {
    const task = b3State.tasks[decodeURIComponent(taskProofEvMatch[1])];
    if (!task || auth.account.role !== "DEALER" || task.owner_user_id !== auth.account.user_id) {
      sendError(res, 403, "FORBIDDEN", "Only owning dealer may upload proof.");
      return true;
    }
    const evId = `ev_prf_${randomUUID().slice(0, 8)}`;
    const rec = {
      evidence_id: evId,
      audit_id: task.audit_id,
      rule_id: task.rule_id,
      uploaded_by: auth.account.user_id,
      media_type: "image/png",
      byte_size: VALID_PNG_BYTES.length,
      private_url: `/api/v1/evidence/${evId}/file`,
      sha256_hex: createHash("sha256").update(VALID_PNG_BYTES).digest("hex"),
      processing_status: "completed",
      quality_warnings: [],
      uploaded_at: new Date().toISOString(),
      submission_id: null,
      submission_version: null,
      original_filename: "proof.png",
      bytes: VALID_PNG_BYTES,
    };
    coreState.evidenceFiles = coreState.evidenceFiles || {};
    coreState.evidenceFiles[evId] = rec;
    const out = { ...rec };
    delete out.bytes;
    sendJson(res, 201, out);
    return true;
  }

  // Task proof submit
  const taskProofMatch = /^\/api\/v1\/tasks\/([^/]+)\/proof$/.exec(pathname);
  if (method === "POST" && taskProofMatch) {
    const task = b3State.tasks[decodeURIComponent(taskProofMatch[1])];
    if (!task || auth.account.role !== "DEALER" || task.owner_user_id !== auth.account.user_id) {
      sendError(res, 403, "FORBIDDEN", "Forbidden.");
      return true;
    }
    const expRev = parseStrongIfMatch(req.headers["if-match"]);
    if (expRev === null || expRev !== task.revision) {
      sendError(res, 412, "PRECONDITION_FAILED", "Task revision mismatch.");
      return true;
    }
    const body = await readJsonBody(req);
    const proofId = `prf_${task.proof_attempts.length + 1}`;
    task.proof_attempts.push({
      proof_id: proofId,
      task_id: task.task_id,
      attempt_number: task.proof_attempts.length + 1,
      submitted_by: auth.account.user_id,
      evidence_ids: body?.evidence_ids || [],
      note: body?.note || null,
      status: "pending_verification",
      submitted_at: new Date().toISOString(),
    });
    task.status = "awaiting_verification";
    task.revision += 1;
    res.setHeader("ETag", `"${task.revision}"`);
    const copy = { ...task };
    delete copy.task_labels;
    sendJson(res, 200, copy);
    return true;
  }

  // Task decision (65 -> 85 -> 85 on reject -> 100 closed)
  const taskDecMatch = /^\/api\/v1\/tasks\/([^/]+)\/decision$/.exec(pathname);
  if (method === "POST" && taskDecMatch) {
    const task = b3State.tasks[decodeURIComponent(taskDecMatch[1])];
    if (!task) {
      sendError(res, 404, "NOT_FOUND", "Task not found.");
      return true;
    }
    if (auth.account.role !== "AUDITOR") {
      sendError(res, 403, "FORBIDDEN", "Assigned auditor only.");
      return true;
    }
    const expRev = parseStrongIfMatch(req.headers["if-match"]);
    if (expRev === null || expRev !== task.revision) {
      sendError(res, 412, "PRECONDITION_FAILED", "Task revision mismatch.");
      return true;
    }
    const body = await readJsonBody(req);
    const idemKey = req.headers["idempotency-key"];
    if (!idemKey) {
      sendError(res, 422, "MISSING_MANDATORY_HEADER", "Idempotency-Key required.");
      return true;
    }
    const proof = task.proof_attempts.find((p) => p.proof_id === body?.proof_id);
    if (!proof || proof.status !== "pending_verification") {
      sendError(res, 409, "STALE_PROOF_TARGET", "Proof target is no longer pending.");
      return true;
    }
    const aud = coreState.audits[task.audit_id];
    task.decisions.push({
      decision_id: `pvd_${randomUUID().slice(0, 8)}`,
      proof_id: proof.proof_id,
      task_id: task.task_id,
      auditor_user_id: auth.account.user_id,
      decision: body.decision,
      reason: body.reason,
      decided_at: new Date().toISOString(),
    });
    if (body.decision === "accept") {
      proof.status = "accepted";
      task.status = "resolved";
      task.verified_credit_granted = true;
      task.resolved_by = auth.account.user_id;
      task.resolved_at = new Date().toISOString();
      task.revision += 1;
      const openLeft = Object.values(b3State.tasks).filter(
        (t) => t.audit_id === task.audit_id && t.status !== "resolved",
      ).length;
      if (openLeft === 0 && aud) {
        aud.status = "closed";
        aud.revision = (aud.revision ?? 1) + 1;
      }
    } else {
      proof.status = "rejected";
      task.status = "in_progress";
      task.revision += 1;
    }
    res.setHeader("ETag", `"${task.revision}"`);
    const copy = { ...task };
    delete copy.task_labels;
    sendJson(res, 200, {
      task: copy,
      audit_status: aud?.status || "correction_open",
      audit_revision: aud?.revision ?? 8,
      score: computeB3Score(b3State, task.audit_id),
    });
    return true;
  }

  // Analytics
  if (method === "GET" && pathname === "/api/v1/analytics/overview") {
    const sc = computeB3Score(b3State, "aud_b3_demo");
    const tasks = Object.values(b3State.tasks);
    sendJson(res, 200, {
      scored_audits: 1,
      average_original_score: sc.original_score_display,
      average_current_score: sc.current_score_display,
      open_tasks: tasks.filter((t) => t.status !== "resolved").length,
      resolved_tasks: tasks.filter((t) => t.status === "resolved").length,
      overdue_tasks: 0,
    });
    return true;
  }
  if (method === "GET" && pathname === "/api/v1/analytics/categories") {
    sendJson(res, 200, [
      { category: "critical", pass: 0, fail: 1, not_applicable: 0, repeat_fails: 0, pass_rate_pct: "0.0" },
      { category: "major", pass: 2, fail: 1, not_applicable: 0, repeat_fails: 0, pass_rate_pct: "66.7" },
      { category: "minor", pass: 2, fail: 0, not_applicable: 0, repeat_fails: 0, pass_rate_pct: "100.0" },
    ]);
    return true;
  }
  if (method === "GET" && pathname === "/api/v1/analytics/trends") {
    const sc = computeB3Score(b3State, "aud_b3_demo");
    sendJson(res, 200, [
      { ist_date: "2026-12-23", audit_count: 1, average_original_score: sc.original_score_display, average_current_score: sc.current_score_display },
    ]);
    return true;
  }
  if (method === "GET" && pathname === "/api/v1/analytics/rankings") {
    if (auth.account.role === "DEALER") {
      sendError(res, 403, "FORBIDDEN", "Outlets cannot view peer rankings.");
      return true;
    }
    const sc = computeB3Score(b3State, "aud_b3_demo");
    sendJson(res, 200, {
      rankings: [
        {
          rank: 1,
          outlet_id: "out_test_1",
          outlet_code: "TST-001",
          outlet_name: "Test Outlet Alpha",
          region: "West",
          audit_id: "aud_b3_demo",
          original_score: sc.original_score_display,
          current_score: sc.current_score_display,
          regional_average_original_score: sc.original_score_display,
          regional_average_current_score: sc.current_score_display,
          ranking_basis: "original_score",
        },
      ],
      regional_averages: { West: sc.original_score_display },
    });
    return true;
  }
  if (method === "GET" && pathname === "/api/v1/analytics/corrective-actions") {
    const tasks = Object.values(b3State.tasks);
    const byStatus = { open: 0, in_progress: 0, awaiting_verification: 0, resolved: 0 };
    for (const t of tasks) byStatus[t.status] = (byStatus[t.status] || 0) + 1;
    sendJson(res, 200, {
      total_tasks: tasks.length,
      by_status: byStatus,
      closure_rate_pct: roundHalfUpPct(100 * byStatus.resolved, tasks.length),
    });
    return true;
  }
  if (method === "GET" && pathname === "/api/v1/analytics/drilldown") {
    const sc = computeB3Score(b3State, "aud_b3_demo");
    sendJson(res, 200, [
      {
        audit_id: "aud_b3_demo",
        outlet_id: "out_test_1",
        outlet_code: "TST-001",
        checklist_id: "chk_demo_v3",
        checklist_version: "1.0.0",
        approved_at: b3State.baselines.aud_b3_demo.approved_at,
        original_score: sc.original_score_display,
        current_score: sc.current_score_display,
        verified_weight_v: sc.verified_weight_v,
        audit_status: coreState.audits.aud_b3_demo?.status || "correction_open",
      },
    ]);
    return true;
  }

  // Notifications
  if (method === "GET" && pathname === "/api/v1/notifications/unread-count") {
    const unread = b3State.notifications.filter(
      (n) => n.recipient_user_id === auth.account.user_id && n.read_at === null,
    ).length;
    sendJson(res, 200, { unread_count: unread });
    return true;
  }
  if (method === "GET" && pathname === "/api/v1/notifications") {
    const mine = b3State.notifications.filter(
      (n) => n.recipient_user_id === auth.account.user_id,
    );
    const unreadOnly = reqUrl.searchParams.get("unread_only") === "true";
    const items = unreadOnly ? mine.filter((n) => n.read_at === null) : mine;
    const unreadCount = mine.filter((n) => n.read_at === null).length;
    sendJson(res, 200, { items, total: items.length, unread_count: unreadCount });
    return true;
  }
  const ntfReadMatch = /^\/api\/v1\/notifications\/([^/]+)\/read$/.exec(pathname);
  if (method === "POST" && ntfReadMatch) {
    const n = b3State.notifications.find(
      (x) =>
        x.notification_id === decodeURIComponent(ntfReadMatch[1]) &&
        x.recipient_user_id === auth.account.user_id,
    );
    if (!n) {
      sendError(res, 404, "NOT_FOUND", "Notification not found.");
      return true;
    }
    if (!n.read_at) n.read_at = new Date().toISOString();
    sendJson(res, 200, n);
    return true;
  }

  // Reports
  const listRptMatch = /^\/api\/v1\/audits\/([^/]+)\/reports$/.exec(pathname);
  if (method === "GET" && listRptMatch) {
    const audId = decodeURIComponent(listRptMatch[1]);
    let items = Object.values(b3State.reports).filter((r) => r.audit_id === audId);
    if (auth.account.role === "DEALER") items = items.filter((r) => r.audience === "dealer");
    sendJson(res, 200, items);
    return true;
  }
  if (method === "POST" && listRptMatch) {
    const audId = decodeURIComponent(listRptMatch[1]);
    const body = await readJsonBody(req);
    const aud = coreState.audits[audId];
    const rptId = `rpt_${randomUUID().slice(0, 8)}`;
    const rpt = {
      report_id: rptId,
      audit_id: audId,
      stage: body?.stage || "baseline",
      audience: auth.account.role === "DEALER" ? "dealer" : body?.audience === "dealer" ? "dealer" : "internal_auditor",
      audit_revision: aud?.revision ?? 8,
      status: "ready",
      sha256_hex: createHash("sha256").update(MINIMAL_PDF_BYTES).digest("hex"),
      byte_size: MINIMAL_PDF_BYTES.length,
      failure_code: null,
      generated_at: new Date().toISOString(),
      created_at: new Date().toISOString(),
      download_url: `/api/v1/reports/${rptId}/download`,
    };
    b3State.reports[rptId] = rpt;
    sendJson(res, 201, rpt);
    return true;
  }
  const dlRptMatch = /^\/api\/v1\/reports\/([^/]+)\/download$/.exec(pathname);
  if (method === "GET" && dlRptMatch) {
    const rpt = b3State.reports[decodeURIComponent(dlRptMatch[1])];
    if (!rpt) {
      sendError(res, 404, "NOT_FOUND", "Report not found.");
      return true;
    }
    if (auth.account.role === "DEALER" && rpt.audience !== "dealer") {
      sendError(res, 403, "FORBIDDEN", "Dealers cannot download internal reports.");
      return true;
    }
    res.statusCode = 200;
    res.setHeader("Content-Type", "application/pdf");
    res.setHeader("Cache-Control", "private, no-store");
    res.setHeader("X-Content-Type-Options", "nosniff");
    res.setHeader("Content-Disposition", `attachment; filename="${rpt.report_id}.pdf"`);
    res.end(MINIMAL_PDF_BYTES);
    return true;
  }

  // Jobs
  const listJobsMatch = /^\/api\/v1\/audits\/([^/]+)\/jobs$/.exec(pathname);
  if (method === "GET" && listJobsMatch) {
    if (auth.account.role === "DEALER") {
      sendError(res, 403, "FORBIDDEN", "Dealers cannot inspect internal jobs.");
      return true;
    }
    sendJson(res, 200, b3State.jobs[decodeURIComponent(listJobsMatch[1])] || []);
    return true;
  }
  const retryJobMatch = /^\/api\/v1\/jobs\/([^/]+)\/retry$/.exec(pathname);
  if (method === "POST" && retryJobMatch) {
    if (auth.account.role === "DEALER") {
      sendError(res, 403, "FORBIDDEN", "Forbidden.");
      return true;
    }
    const jid = decodeURIComponent(retryJobMatch[1]);
    for (const arr of Object.values(b3State.jobs)) {
      const found = arr.find((j) => j.job_id === jid);
      if (found) {
        found.status = "pending";
        found.attempt_count = 0;
        found.error_code = null;
        sendJson(res, 200, found);
        return true;
      }
    }
    sendError(res, 404, "NOT_FOUND", "Job not found.");
    return true;
  }

  return false;
}
