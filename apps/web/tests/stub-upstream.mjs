import http from "node:http";
import { randomUUID } from "node:crypto";
import {
  createBatch3State,
  handleBatch3Route,
  seedBatch3AuditsIntoState,
} from "./stub-b3-handler.mjs";

// Minimal valid 2x2 PNG bytes for synthetic test images (never imported in src/).
const VALID_PNG_BYTES = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAIAAAD91JpzAAAADklEQVR4nGP4z8DwHwAFAAH/iZk9HQAAAABJRU5ErkJggg==",
  "base64",
);

function stripBytes(rec) {
  const meta = { ...rec };
  delete meta.bytes;
  return meta;
}

function createInitialState() {
  const futureDue = new Date(Date.now() + 72 * 3600 * 1000).toISOString();
  const pastDue = new Date(Date.now() - 2 * 3600 * 1000).toISOString();

  return {
    accounts: {
      usr_admin_test: {
        user_id: "usr_admin_test",
        email: "admin@test.auditra.local",
        full_name: "Test Admin",
        role: "ADMIN",
        status: "active",
        password: "AdminTestPassword!9",
        outlet_id: null,
        outlet_name: null,
        created_at: "2026-12-10T08:00:00Z",
        updated_at: "2026-12-10T08:00:00Z",
        disabled_at: null,
      },
      usr_dealer_test: {
        user_id: "usr_dealer_test",
        email: "dealer@test.auditra.local",
        full_name: "Test Dealer One",
        role: "DEALER",
        status: "active",
        password: "DealerTestPassword!9",
        outlet_id: "out_test_1",
        outlet_name: "Test Outlet Alpha",
        created_at: "2026-12-10T08:00:00Z",
        updated_at: "2026-12-10T08:00:00Z",
        disabled_at: null,
      },
      usr_dealer_other: {
        user_id: "usr_dealer_other",
        email: "dealer2@test.auditra.local",
        full_name: "Test Dealer Two",
        role: "DEALER",
        status: "active",
        password: "DealerTestPassword!9",
        outlet_id: "out_test_2",
        outlet_name: "Test Outlet Beta",
        created_at: "2026-12-10T08:00:00Z",
        updated_at: "2026-12-10T08:00:00Z",
        disabled_at: null,
      },
      usr_auditor_test: {
        user_id: "usr_auditor_test",
        email: "auditor@test.auditra.local",
        full_name: "Test Auditor One",
        role: "AUDITOR",
        status: "active",
        password: "AuditorTestPassword!9",
        outlet_id: null,
        outlet_name: null,
        created_at: "2026-12-10T08:00:00Z",
        updated_at: "2026-12-10T08:00:00Z",
        disabled_at: null,
      },
      usr_auditor_backup: {
        user_id: "usr_auditor_backup",
        email: "auditor2@test.auditra.local",
        full_name: "Test Auditor Two",
        role: "AUDITOR",
        status: "active",
        password: "AuditorTestPassword!9",
        outlet_id: null,
        outlet_name: null,
        created_at: "2026-12-10T08:00:00Z",
        updated_at: "2026-12-10T08:00:00Z",
        disabled_at: null,
      },
    },
    activationTokens: {},
    sessions: {},
    outlets: {
      out_test_1: {
        outlet_id: "out_test_1",
        code: "TST-001",
        name: "Test Outlet Alpha",
        city: "Mumbai",
        region: "West",
        status: "active",
        assigned_dealer_user_id: "usr_dealer_test",
        assigned_dealer_name: "Test Dealer One",
        assigned_dealer_email: "dealer@test.auditra.local",
        active_audit_count: 1,
        created_at: "2026-12-10T08:00:00Z",
        updated_at: "2026-12-10T08:00:00Z",
      },
      out_test_2: {
        outlet_id: "out_test_2",
        code: "TST-002",
        name: "Test Outlet Beta",
        city: "Delhi",
        region: "North",
        status: "active",
        assigned_dealer_user_id: "usr_dealer_other",
        assigned_dealer_name: "Test Dealer Two",
        assigned_dealer_email: "dealer2@test.auditra.local",
        active_audit_count: 1,
        created_at: "2026-12-10T08:00:00Z",
        updated_at: "2026-12-10T08:00:00Z",
      },
    },
    checklists: {
      chk_test_v2: {
        checklist_id: "chk_test_v2",
        title: "Test Retail Audit Checklist",
        description: "Multi-rule test checklist for Batch 2 E2E.",
        latest_version: "1.0.0",
        versions: {
          "1.0.0": {
            checklist_id: "chk_test_v2",
            version: "1.0.0",
            title: "Test Retail Audit Checklist",
            description: "Multi-rule test checklist for Batch 2 E2E.",
            status: "published",
            published_at: "2026-12-11T09:00:00Z",
            created_by: "usr_admin_test",
            created_at: "2026-12-11T08:00:00Z",
            rules: [
              {
                rule_id: "rule_counter_unobstructed",
                title: "Counter Unobstructed",
                category: "store_operations",
                criterion: "Checkout counter and customer approach must be unobstructed.",
                required_view: "Capture full counter and floor approach.",
                weight: 5,
                severity: "critical",
                na_eligible: false,
                reference_image_required: true,
                reference_image_id: "ref_counter_std",
                reference_image_url: "/api/v1/reference-images/ref_counter_std/file",
                display_order: 1,
              },
              {
                rule_id: "rule_promo_standee",
                title: "Promotional Standee Present",
                category: "brand_merchandising",
                criterion: "Promotional standee placed upright or marked N/A if kiosk lacks floor bay.",
                required_view: "Capture customer entrance promotional bay.",
                weight: 2,
                severity: "minor",
                na_eligible: true,
                reference_image_required: false,
                reference_image_id: null,
                reference_image_url: null,
                display_order: 2,
              },
            ],
          },
        },
      },
    },
    referenceImages: {
      ref_counter_std: {
        reference_image_id: "ref_counter_std",
        media_type: "image/png",
        bytes: VALID_PNG_BYTES,
      },
    },
    evidenceFiles: {
      ev_seed_1: {
        evidence_id: "ev_seed_1",
        audit_id: "aud_test_submitted",
        rule_id: "rule_counter_unobstructed",
        uploaded_by: "usr_dealer_test",
        media_type: "image/png",
        byte_size: VALID_PNG_BYTES.length,
        private_url: "/api/v1/evidence/ev_seed_1/file",
        quality_warnings: [
          {
            code: "too_dark",
            severity: "warning",
            guidance: "Retake the photograph with better lighting.",
          },
        ],
        uploaded_at: "2026-12-14T10:00:00Z",
        submission_id: "sub_seed_1",
        submission_version: 1,
        original_filename: "counter_sub.png",
        bytes: VALID_PNG_BYTES,
      },
      ev_seed_2: {
        evidence_id: "ev_seed_2",
        audit_id: "aud_test_submitted",
        rule_id: "rule_promo_standee",
        uploaded_by: "usr_dealer_test",
        media_type: "image/png",
        byte_size: VALID_PNG_BYTES.length,
        private_url: "/api/v1/evidence/ev_seed_2/file",
        quality_warnings: [],
        uploaded_at: "2026-12-14T10:01:00Z",
        submission_id: "sub_seed_1",
        submission_version: 1,
        original_filename: "standee_sub.png",
        bytes: VALID_PNG_BYTES,
      },
    },
    audits: {
      aud_test_assigned: {
        audit_id: "aud_test_assigned",
        outlet_id: "out_test_1",
        checklist_id: "chk_test_v2",
        checklist_version: "1.0.0",
        assigned_auditor_user_id: "usr_auditor_test",
        status: "assigned",
        due_at: futureDue,
        active_retake_due_at: null,
        rules: null, // frozen snapshot initialized below
        draft: {
          audit_id: "aud_test_assigned",
          submission_id: null,
          submission_version: null,
          rule_evidence_map: {},
          na_requests: [],
          updated_at: null,
        },
        submissions: [],
        findings: {},
        decisions: {},
        decision_history: {},
        retakes: [],
        events: [
          {
            event_id: "evt_seed_1",
            audit_id: "aud_test_assigned",
            actor_user_id: "usr_admin_test",
            actor_name: "Test Admin",
            actor_role: "ADMIN",
            event_type: "audit_assigned",
            summary: "Assigned Test Retail Audit Checklist v1.0.0",
            payload: null,
            created_at: "2026-12-14T08:00:00Z",
          },
        ],
        summary_note: null,
      },
      aud_test_submitted: {
        audit_id: "aud_test_submitted",
        outlet_id: "out_test_1",
        checklist_id: "chk_test_v2",
        checklist_version: "1.0.0",
        assigned_auditor_user_id: "usr_auditor_test",
        status: "submitted",
        due_at: futureDue,
        active_retake_due_at: null,
        rules: null,
        draft: {
          audit_id: "aud_test_submitted",
          submission_id: "sub_seed_1",
          submission_version: 1,
          rule_evidence_map: {
            rule_counter_unobstructed: ["ev_seed_1"],
            rule_promo_standee: ["ev_seed_2"],
          },
          na_requests: [],
          updated_at: "2026-12-14T10:02:00Z",
        },
        submissions: [
          {
            submission_id: "sub_seed_1",
            audit_id: "aud_test_submitted",
            submission_version: 1,
            submission_type: "initial",
            status: "submitted",
            submitted_at: "2026-12-14T10:02:00Z",
            analysis_job_ids: ["job_seed_1", "job_seed_2"],
            processing_status: "completed",
            rule_evidence_map: {
              rule_counter_unobstructed: ["ev_seed_1"],
              rule_promo_standee: ["ev_seed_2"],
            },
          },
        ],
        findings: {
          rule_counter_unobstructed: {
            finding_id: "fnd_seed_1",
            job_id: "job_seed_1",
            audit_id: "aud_test_submitted",
            rule_id: "rule_counter_unobstructed",
            submission_id: "sub_seed_1",
            submission_version: 1,
            evidence_ids: ["ev_seed_1"],
            processing_status: "completed",
            proposed_outcome: "fail",
            observation: "Boxes obstruct the front counter path.",
            bounding_regions: [
              {
                evidence_id: "ev_seed_1",
                label: "Obstructing boxes",
                x_min: 0.15,
                y_min: 0.2,
                x_max: 0.7,
                y_max: 0.85,
              },
              {
                // Intentionally invalid region to verify UI filters it out cleanly
                evidence_id: "ev_seed_1",
                label: "Invalid inverted box",
                x_min: 0.8,
                y_min: 0.2,
                x_max: 0.3,
                y_max: 0.8,
              },
            ],
            quality_warnings: [],
            advisory_only: true,
            model_name: "gemini-3.5-flash-lite",
            prompt_version: "b2-v1.0",
            completed_at: "2026-12-14T10:03:00Z",
          },
          rule_promo_standee: {
            finding_id: "fnd_seed_2",
            job_id: "job_seed_2",
            audit_id: "aud_test_submitted",
            rule_id: "rule_promo_standee",
            submission_id: "sub_seed_1",
            submission_version: 1,
            evidence_ids: ["ev_seed_2"],
            processing_status: "provider_unavailable",
            proposed_outcome: null,
            observation: "Vision provider unavailable during scheduled analysis.",
            bounding_regions: [],
            quality_warnings: [],
            advisory_only: true,
            model_name: null,
            prompt_version: "b2-v1.0",
            completed_at: null,
          },
        },
        decisions: {},
        decision_history: {},
        retakes: [],
        events: [
          {
            event_id: "evt_seed_2",
            audit_id: "aud_test_submitted",
            actor_user_id: "usr_dealer_test",
            actor_name: "Test Dealer One",
            actor_role: "DEALER",
            event_type: "submission_created",
            summary: "Submitted initial evidence v1",
            payload: null,
            created_at: "2026-12-14T10:02:00Z",
          },
        ],
        summary_note: null,
      },
      aud_test_other_outlet: {
        audit_id: "aud_test_other_outlet",
        outlet_id: "out_test_2",
        checklist_id: "chk_test_v2",
        checklist_version: "1.0.0",
        assigned_auditor_user_id: "usr_auditor_backup",
        status: "assigned",
        due_at: pastDue,
        active_retake_due_at: null,
        rules: null,
        draft: {
          audit_id: "aud_test_other_outlet",
          submission_id: null,
          submission_version: null,
          rule_evidence_map: {},
          na_requests: [],
          updated_at: null,
        },
        submissions: [],
        findings: {},
        decisions: {},
        decision_history: {},
        retakes: [],
        events: [],
        summary_note: null,
      },
    },
    findingDelayMsByRule: {},
  };
}

let state = createInitialState();
let b3State = createBatch3State();
seedBatch3AuditsIntoState(state, b3State);

function snapshotChecklistRules(checklistId, version) {
  const ver = state.checklists[checklistId]?.versions[version];
  return ver ? structuredClone(ver.rules) : [];
}

for (const aud of Object.values(state.audits)) {
  if (!aud.rules) {
    aud.rules = snapshotChecklistRules(aud.checklist_id, aud.checklist_version);
  }
}

function sendJson(res, status, data, extraHeaders = {}) {
  const body = JSON.stringify(data);
  res.writeHead(status, {
    "Content-Type": "application/json",
    "Cache-Control": "no-store",
    ...extraHeaders,
  });
  res.end(body);
}

function sendError(res, status, code, message) {
  sendJson(res, status, {
    error: {
      code,
      message,
      details: null,
      request_id: `req_${randomUUID().slice(0, 8)}`,
    },
    detail: message,
  });
}

function parseCookies(req) {
  const raw = req.headers.cookie || "";
  const map = {};
  for (const part of raw.split(";")) {
    const idx = part.indexOf("=");
    if (idx > 0) {
      map[part.slice(0, idx).trim()] = part.slice(idx + 1).trim();
    }
  }
  return map;
}

function getAuthenticatedSession(req) {
  const cookies = parseCookies(req);
  const sid = cookies.auditra_session;
  if (!sid || !state.sessions[sid]) {
    return null;
  }
  const sess = state.sessions[sid];
  const account = state.accounts[sess.user_id];
  if (!account || account.status !== "active") {
    delete state.sessions[sid];
    return null;
  }
  return { sid, sess, account };
}

function sanitizeAccount(acct) {
  const outlet = acct.outlet_id ? state.outlets[acct.outlet_id] : null;
  return {
    user_id: acct.user_id,
    email: acct.email,
    full_name: acct.full_name,
    role: acct.role,
    status: acct.status,
    outlet_id: acct.outlet_id,
    outlet_name: outlet ? outlet.name : acct.outlet_name ?? null,
    created_at: acct.created_at,
    updated_at: acct.updated_at,
    disabled_at: acct.disabled_at,
  };
}

function verifyCsrf(req, auth) {
  const hdr = req.headers["x-csrf-token"];
  return Boolean(hdr && hdr === auth.sess.csrf_token);
}

function readRawBody(req) {
  return new Promise((resolve) => {
    const chunks = [];
    req.on("data", (c) => chunks.push(Buffer.isBuffer(c) ? c : Buffer.from(c)));
    req.on("end", () => resolve(Buffer.concat(chunks)));
  });
}

async function readJsonBody(req) {
  const buf = await readRawBody(req);
  try {
    return JSON.parse(buf.toString("utf8"));
  } catch {
    return null;
  }
}

function parseMultipart(buf, contentType) {
  const match = /boundary=([^;]+)/i.exec(contentType || "");
  if (!match) {
    return null;
  }
  const boundary = match[1].trim().replace(/^"|"$/g, "");
  const parts = {};
  const text = buf.toString("latin1");
  const segments = text.split(`--${boundary}`);
  for (const seg of segments) {
    const headerEnd = seg.indexOf("\r\n\r\n");
    if (headerEnd === -1) continue;
    const headerStr = seg.slice(0, headerEnd);
    const bodyLatin1 = seg.slice(headerEnd + 4, seg.endsWith("\r\n") ? -2 : undefined);
    const nameMatch = /name="([^"]+)"/.exec(headerStr);
    if (!nameMatch) continue;
    const fieldName = nameMatch[1];
    const filenameMatch = /filename="([^"]*)"/.exec(headerStr);
    const typeMatch = /Content-Type:\s*([^\r\n]+)/i.exec(headerStr);
    if (filenameMatch) {
      parts[fieldName] = {
        filename: filenameMatch[1],
        mediaType: (typeMatch?.[1] || "application/octet-stream").trim().toLowerCase(),
        bytes: Buffer.from(bodyLatin1, "latin1"),
      };
    } else {
      parts[fieldName] = Buffer.from(bodyLatin1, "latin1").toString("utf8");
    }
  }
  return parts;
}

function computeIsOverdue(aud) {
  if (!["assigned", "in_progress", "retake_requested"].includes(aud.status)) {
    return false;
  }
  const target =
    aud.status === "retake_requested" && aud.active_retake_due_at
      ? aud.active_retake_due_at
      : aud.due_at;
  return Date.now() > Date.parse(target);
}

function buildAuditSummary(aud) {
  const outlet = state.outlets[aud.outlet_id];
  const auditor = aud.assigned_auditor_user_id
    ? state.accounts[aud.assigned_auditor_user_id]
    : null;
  const dealer = outlet?.assigned_dealer_user_id
    ? state.accounts[outlet.assigned_dealer_user_id]
    : null;
  const ver = state.checklists[aud.checklist_id]?.versions[aud.checklist_version];
  const readyCount = Object.keys(aud.draft.rule_evidence_map).filter(
    (k) => (aud.draft.rule_evidence_map[k] || []).length > 0,
  ).length + aud.draft.na_requests.length;

  return {
    audit_id: aud.audit_id,
    outlet_id: aud.outlet_id,
    outlet_code: outlet?.code ?? null,
    outlet_name: outlet?.name ?? aud.outlet_id,
    outlet_city: outlet?.city ?? null,
    checklist_id: aud.checklist_id,
    checklist_version: aud.checklist_version,
    checklist_title: ver?.title ?? aud.checklist_id,
    assigned_auditor_user_id: aud.assigned_auditor_user_id,
    assigned_auditor_name: auditor?.full_name ?? null,
    assigned_dealer_user_id: outlet?.assigned_dealer_user_id ?? null,
    assigned_dealer_name: dealer?.full_name ?? null,
    status: aud.status,
    lifecycle_version: aud.lifecycle_version ?? "v2",
    revision: aud.revision ?? 1,
    due_at: aud.due_at,
    active_retake_due_at: aud.active_retake_due_at,
    is_overdue: computeIsOverdue(aud),
    total_rules: aud.rules.length,
    ready_rules: readyCount,
    has_open_retake: aud.retakes.some((r) => r.status === "open"),
    latest_submission_version:
      aud.submissions.length > 0
        ? aud.submissions[aud.submissions.length - 1].submission_version
        : null,
    submitted_at:
      aud.submissions.length > 0
        ? aud.submissions[aud.submissions.length - 1].submitted_at
        : null,
    reviewed_at: aud.status === "review_completed" ? new Date().toISOString() : null,
  };
}

function buildAuditDetail(aud, role) {
  const base = buildAuditSummary(aud);
  const latestSub =
    aud.submissions.length > 0
      ? aud.submissions[aud.submissions.length - 1]
      : null;

  const approvedOutcomes =
    aud.status === "review_completed"
      ? Object.values(aud.decisions)
      : [];

  return {
    ...base,
    rules: aud.rules,
    latest_submission: latestSub
      ? {
          submission_id: latestSub.submission_id,
          audit_id: aud.audit_id,
          submission_version: latestSub.submission_version,
          submission_type: latestSub.submission_type,
          status: latestSub.status,
          submitted_at: latestSub.submitted_at,
          analysis_job_ids: latestSub.analysis_job_ids,
          processing_status: latestSub.processing_status,
        }
      : null,
    retakes: aud.retakes,
    approved_outcomes: role === "DEALER" && aud.status !== "review_completed" ? [] : approvedOutcomes,
    summary_note: aud.status === "review_completed" ? aud.summary_note : null,
  };
}

function canAccessAudit(aud, account) {
  if (account.role === "ADMIN") return true;
  if (account.role === "AUDITOR") {
    return aud.assigned_auditor_user_id === account.user_id;
  }
  const outlet = state.outlets[aud.outlet_id];
  return outlet?.assigned_dealer_user_id === account.user_id;
}

const server = http.createServer(async (req, res) => {
  const reqUrl = new URL(req.url || "/", "http://127.0.0.1");
  const pathname = reqUrl.pathname;
  const method = req.method || "GET";

  // Test harness reset & simulation controls (never present in production backend)
  if (method === "POST" && pathname === "/__test/reset") {
    state = createInitialState();
    b3State = createBatch3State();
    seedBatch3AuditsIntoState(state, b3State);
    for (const aud of Object.values(state.audits)) {
      if (!aud.rules) {
        aud.rules = snapshotChecklistRules(
          aud.checklist_id,
          aud.checklist_version,
        );
      }
    }
    sendJson(res, 200, { reset: true });
    return;
  }

  if (method === "POST" && pathname === "/__test/config") {
    const body = await readJsonBody(req);
    if (body && body.findingDelayMsByRule) {
      state.findingDelayMsByRule = {
        ...state.findingDelayMsByRule,
        ...body.findingDelayMsByRule,
      };
    }
    sendJson(res, 200, { ok: true });
    return;
  }

  // Health
  if (method === "GET" && pathname === "/health/live") {
    sendJson(res, 200, {
      status: "live",
      service: "auditra-stub-api",
      version: "0.2.0",
    });
    return;
  }
  if (method === "GET" && pathname === "/health/ready") {
    sendJson(res, 200, {
      status: "ready",
      service: "auditra-stub-api",
      database: "connected",
      detail: null,
    });
    return;
  }

  // Auth public
  if (method === "POST" && pathname === "/api/v1/auth/login") {
    const body = await readJsonBody(req);
    const email = (body?.email || "").trim().toLowerCase();
    const acct = Object.values(state.accounts).find((a) => a.email === email);
    if (!acct || acct.password !== body?.password) {
      sendError(res, 401, "INVALID_CREDENTIALS", "Invalid email or password.");
      return;
    }
    if (acct.status === "disabled") {
      sendError(res, 403, "ACCOUNT_DISABLED", "This account has been disabled.");
      return;
    }
    if (acct.status === "pending_activation") {
      sendError(
        res,
        403,
        "ACCOUNT_PENDING_ACTIVATION",
        "Activate your account before signing in.",
      );
      return;
    }
    const sid = `sess_${randomUUID()}`;
    const csrf = `csrf_${randomUUID()}`;
    state.sessions[sid] = { user_id: acct.user_id, csrf_token: csrf };
    res.setHeader("Set-Cookie", [
      `auditra_session=${sid}; Path=/; HttpOnly; SameSite=Lax`,
      `auditra_csrf=${csrf}; Path=/; SameSite=Lax`,
    ]);
    sendJson(res, 200, {
      account: sanitizeAccount(acct),
      csrf_token: csrf,
    });
    return;
  }

  if (method === "GET" && pathname === "/api/v1/auth/activate/validate") {
    const tok = reqUrl.searchParams.get("token") || "";
    const entry = state.activationTokens[tok];
    if (!entry || entry.used) {
      sendError(res, 410, "ACTIVATION_INVALID", "Activation token is invalid or already used.");
      return;
    }
    const acct = state.accounts[entry.user_id];
    sendJson(res, 200, {
      valid: true,
      email: acct.email,
      full_name: acct.full_name,
      expires_at: entry.expires_at,
      password_policy: "Minimum 10 characters.",
    });
    return;
  }

  if (method === "POST" && pathname === "/api/v1/auth/activate") {
    const body = await readJsonBody(req);
    const tok = body?.token || "";
    const pwd = body?.password || "";
    const entry = state.activationTokens[tok];
    if (!entry || entry.used) {
      sendError(res, 410, "ACTIVATION_INVALID", "Activation token is invalid or already used.");
      return;
    }
    if (pwd.length < 10) {
      sendError(res, 422, "WEAK_PASSWORD", "Password must be at least 10 characters.");
      return;
    }
    entry.used = true;
    const acct = state.accounts[entry.user_id];
    acct.password = pwd;
    acct.status = "active";
    acct.updated_at = new Date().toISOString();
    sendJson(res, 200, { activated: true });
    return;
  }

  // Authenticated routes
  const auth = getAuthenticatedSession(req);
  if (!auth) {
    sendError(res, 401, "SESSION_EXPIRED", "Authentication required.");
    return;
  }

  if (method === "GET" && pathname === "/api/v1/auth/me") {
    sendJson(res, 200, {
      account: sanitizeAccount(auth.account),
      csrf_token: auth.sess.csrf_token,
    });
    return;
  }

  // CSRF check on mutations
  if (method !== "GET" && method !== "HEAD") {
    if (!verifyCsrf(req, auth)) {
      sendError(res, 403, "CSRF_INVALID", "Invalid or missing CSRF token.");
      return;
    }
  }

  // Batch 3 stateful handler
  const handledB3 = await handleBatch3Route({
    req,
    res,
    pathname,
    reqUrl,
    method,
    auth,
    coreState: state,
    b3State,
    sendJson,
    sendError,
    readJsonBody,
  });
  if (handledB3) {
    return;
  }

  if (method === "POST" && pathname === "/api/v1/auth/logout") {
    delete state.sessions[auth.sid];
    res.setHeader("Set-Cookie", [
      "auditra_session=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax",
      "auditra_csrf=; Path=/; Max-Age=0; SameSite=Lax",
    ]);
    res.writeHead(204, { "Cache-Control": "no-store" });
    res.end();
    return;
  }

  if (method === "POST" && pathname === "/api/v1/auth/change-password") {
    const body = await readJsonBody(req);
    if (body?.current_password !== auth.account.password) {
      sendError(res, 400, "WRONG_PASSWORD", "Current password is incorrect.");
      return;
    }
    if (!body?.new_password || body.new_password.length < 10) {
      sendError(res, 422, "WEAK_PASSWORD", "New password must be at least 10 characters.");
      return;
    }
    auth.account.password = body.new_password;
    // Rotate session and revoke prior sessions
    for (const [k, s] of Object.entries(state.sessions)) {
      if (s.user_id === auth.account.user_id) {
        delete state.sessions[k];
      }
    }
    const newSid = `sess_${randomUUID()}`;
    const newCsrf = `csrf_${randomUUID()}`;
    state.sessions[newSid] = { user_id: auth.account.user_id, csrf_token: newCsrf };
    res.setHeader("Set-Cookie", [
      `auditra_session=${newSid}; Path=/; HttpOnly; SameSite=Lax`,
      `auditra_csrf=${newCsrf}; Path=/; SameSite=Lax`,
    ]);
    sendJson(res, 200, {
      account: sanitizeAccount(auth.account),
      csrf_token: newCsrf,
    });
    return;
  }

  // Admin Overview
  if (method === "GET" && pathname === "/api/v1/admin/overview") {
    if (auth.account.role !== "ADMIN") {
      sendError(res, 403, "FORBIDDEN", "Administrator access required.");
      return;
    }
    const allAudits = Object.values(state.audits);
    const activeOutlets = Object.values(state.outlets).filter(
      (o) => o.status === "active",
    );
    const allEvents = allAudits.flatMap((a) => a.events).slice(-10).reverse();
    sendJson(res, 200, {
      total_outlets: activeOutlets.length,
      total_assigned_audits: allAudits.length,
      pending_submissions: allAudits.filter((a) =>
        ["assigned", "in_progress", "retake_requested"].includes(a.status),
      ).length,
      awaiting_review: allAudits.filter((a) =>
        ["submitted", "in_review", "resubmitted"].includes(a.status),
      ).length,
      overdue_audits: allAudits.filter((a) => computeIsOverdue(a)).length,
      recent_activity: allEvents,
    });
    return;
  }

  // Admin Accounts
  if (pathname === "/api/v1/admin/accounts") {
    if (auth.account.role !== "ADMIN") {
      sendError(res, 403, "FORBIDDEN", "Administrator access required.");
      return;
    }
    if (method === "GET") {
      const search = (reqUrl.searchParams.get("search") || "").trim().toLowerCase();
      const role = reqUrl.searchParams.get("role") || "";
      const status = reqUrl.searchParams.get("status") || "";
      const page = Number(reqUrl.searchParams.get("page") || "1");
      const pageSize = Number(reqUrl.searchParams.get("page_size") || "15");
      let list = Object.values(state.accounts).map(sanitizeAccount);
      if (search) {
        list = list.filter(
          (a) =>
            a.email.toLowerCase().includes(search) ||
            a.full_name.toLowerCase().includes(search),
        );
      }
      if (role) list = list.filter((a) => a.role === role);
      if (status) list = list.filter((a) => a.status === status);
      const total = list.length;
      const totalPages = Math.max(1, Math.ceil(total / pageSize));
      const items = list.slice((page - 1) * pageSize, page * pageSize);
      sendJson(res, 200, {
        items,
        total,
        page,
        page_size: pageSize,
        total_pages: totalPages,
      });
      return;
    }
    if (method === "POST") {
      const body = await readJsonBody(req);
      const email = (body?.email || "").trim().toLowerCase();
      if (Object.values(state.accounts).some((a) => a.email === email)) {
        sendError(res, 409, "DUPLICATE_EMAIL", "Email already registered.");
        return;
      }
      const userId = `usr_${randomUUID().slice(0, 8)}`;
      const acct = {
        user_id: userId,
        email,
        full_name: body.full_name,
        role: body.role,
        status: "pending_activation",
        password: "",
        outlet_id: body.role === "DEALER" ? body.outlet_id || null : null,
        outlet_name: null,
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
        disabled_at: null,
      };
      state.accounts[userId] = acct;
      const tok = `act_${randomUUID().replace(/-/g, "")}`;
      state.activationTokens[tok] = {
        user_id: userId,
        used: false,
        expires_at: new Date(Date.now() + 48 * 3600 * 1000).toISOString(),
      };
      sendJson(res, 201, {
        account: sanitizeAccount(acct),
        activation_url: `/activate?token=${tok}`,
      });
      return;
    }
  }

  const acctActionMatch = /^\/api\/v1\/admin\/accounts\/([^/]+)\/(disable|enable|reissue-activation)$/.exec(
    pathname,
  );
  if (method === "POST" && acctActionMatch) {
    if (auth.account.role !== "ADMIN") {
      sendError(res, 403, "FORBIDDEN", "Administrator access required.");
      return;
    }
    const userId = decodeURIComponent(acctActionMatch[1]);
    const action = acctActionMatch[2];
    const target = state.accounts[userId];
    if (!target) {
      sendError(res, 404, "NOT_FOUND", "Account not found.");
      return;
    }
    if (action === "disable") {
      target.status = "disabled";
      target.disabled_at = new Date().toISOString();
      for (const [sid, s] of Object.entries(state.sessions)) {
        if (s.user_id === userId) delete state.sessions[sid];
      }
      sendJson(res, 200, sanitizeAccount(target));
      return;
    }
    if (action === "enable") {
      target.status = "active";
      target.disabled_at = null;
      sendJson(res, 200, sanitizeAccount(target));
      return;
    }
    const tok = `act_${randomUUID().replace(/-/g, "")}`;
    state.activationTokens[tok] = {
      user_id: userId,
      used: false,
      expires_at: new Date(Date.now() + 48 * 3600 * 1000).toISOString(),
    };
    sendJson(res, 200, {
      activation_url: `/activate?token=${tok}`,
      expires_at: state.activationTokens[tok].expires_at,
    });
    return;
  }

  const acctPatchMatch = /^\/api\/v1\/admin\/accounts\/([^/]+)$/.exec(pathname);
  if (method === "PATCH" && acctPatchMatch) {
    if (auth.account.role !== "ADMIN") {
      sendError(res, 403, "FORBIDDEN", "Administrator access required.");
      return;
    }
    const target = state.accounts[decodeURIComponent(acctPatchMatch[1])];
    if (!target) {
      sendError(res, 404, "NOT_FOUND", "Account not found.");
      return;
    }
    const body = await readJsonBody(req);
    if (body?.full_name) target.full_name = body.full_name;
    if (target.role === "DEALER" && "outlet_id" in (body || {})) {
      target.outlet_id = body.outlet_id || null;
    }
    target.updated_at = new Date().toISOString();
    sendJson(res, 200, sanitizeAccount(target));
    return;
  }

  // Admin Outlets
  if (pathname === "/api/v1/admin/outlets") {
    if (auth.account.role !== "ADMIN") {
      sendError(res, 403, "FORBIDDEN", "Administrator access required.");
      return;
    }
    if (method === "GET") {
      const search = (reqUrl.searchParams.get("search") || "").trim().toLowerCase();
      const status = reqUrl.searchParams.get("status") || "";
      const page = Number(reqUrl.searchParams.get("page") || "1");
      const pageSize = Number(reqUrl.searchParams.get("page_size") || "15");
      let list = Object.values(state.outlets);
      if (search) {
        list = list.filter((o) =>
          `${o.code} ${o.name} ${o.city || ""} ${o.region || ""} ${o.assigned_dealer_name || ""}`
            .toLowerCase()
            .includes(search),
        );
      }
      if (status) list = list.filter((o) => o.status === status);
      const total = list.length;
      const totalPages = Math.max(1, Math.ceil(total / pageSize));
      const items = list.slice((page - 1) * pageSize, page * pageSize);
      sendJson(res, 200, {
        items,
        total,
        page,
        page_size: pageSize,
        total_pages: totalPages,
      });
      return;
    }
    if (method === "POST") {
      const body = await readJsonBody(req);
      const code = (body?.code || "").trim().toUpperCase();
      if (Object.values(state.outlets).some((o) => o.code === code)) {
        sendError(res, 409, "DUPLICATE_OUTLET_CODE", "Outlet code already exists.");
        return;
      }
      const outletId = `out_${randomUUID().slice(0, 8)}`;
      const dealer = body?.assigned_dealer_user_id
        ? state.accounts[body.assigned_dealer_user_id]
        : null;
      const outlet = {
        outlet_id: outletId,
        code,
        name: body.name,
        city: body.city || null,
        region: body.region || null,
        status: "active",
        assigned_dealer_user_id: dealer ? dealer.user_id : null,
        assigned_dealer_name: dealer ? dealer.full_name : null,
        assigned_dealer_email: dealer ? dealer.email : null,
        active_audit_count: 0,
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
      };
      state.outlets[outletId] = outlet;
      if (dealer) {
        dealer.outlet_id = outletId;
        dealer.outlet_name = outlet.name;
      }
      sendJson(res, 201, outlet);
      return;
    }
  }

  const outletDetailMatch = /^\/api\/v1\/admin\/outlets\/([^/]+)$/.exec(pathname);
  if (outletDetailMatch) {
    if (auth.account.role !== "ADMIN") {
      sendError(res, 403, "FORBIDDEN", "Administrator access required.");
      return;
    }
    const outlet = state.outlets[decodeURIComponent(outletDetailMatch[1])];
    if (!outlet) {
      sendError(res, 404, "NOT_FOUND", "Outlet not found.");
      return;
    }
    if (method === "GET") {
      sendJson(res, 200, outlet);
      return;
    }
    if (method === "PATCH") {
      const body = await readJsonBody(req);
      if (body?.code) outlet.code = body.code.trim().toUpperCase();
      if (body?.name) outlet.name = body.name;
      if ("city" in (body || {})) outlet.city = body.city;
      if ("region" in (body || {})) outlet.region = body.region;
      if ("assigned_dealer_user_id" in (body || {})) {
        const dealer = body.assigned_dealer_user_id
          ? state.accounts[body.assigned_dealer_user_id]
          : null;
        outlet.assigned_dealer_user_id = dealer ? dealer.user_id : null;
        outlet.assigned_dealer_name = dealer ? dealer.full_name : null;
        outlet.assigned_dealer_email = dealer ? dealer.email : null;
        if (dealer) {
          dealer.outlet_id = outlet.outlet_id;
          dealer.outlet_name = outlet.name;
        }
      }
      outlet.updated_at = new Date().toISOString();
      sendJson(res, 200, outlet);
      return;
    }
  }

  const outletArchiveMatch = /^\/api\/v1\/admin\/outlets\/([^/]+)\/archive$/.exec(
    pathname,
  );
  if (method === "POST" && outletArchiveMatch) {
    if (auth.account.role !== "ADMIN") {
      sendError(res, 403, "FORBIDDEN", "Administrator access required.");
      return;
    }
    const outlet = state.outlets[decodeURIComponent(outletArchiveMatch[1])];
    if (!outlet) {
      sendError(res, 404, "NOT_FOUND", "Outlet not found.");
      return;
    }
    const hasActive = Object.values(state.audits).some(
      (a) =>
        a.outlet_id === outlet.outlet_id && a.status !== "review_completed",
    );
    if (hasActive) {
      sendError(
        res,
        409,
        "OUTLET_HAS_ACTIVE_WORK",
        "Outlet cannot be archived while audits remain incomplete.",
      );
      return;
    }
    outlet.status = "archived";
    sendJson(res, 200, outlet);
    return;
  }

  // Admin Checklists
  if (pathname === "/api/v1/admin/checklists") {
    if (auth.account.role !== "ADMIN") {
      sendError(res, 403, "FORBIDDEN", "Administrator access required.");
      return;
    }
    if (method === "GET") {
      const items = Object.values(state.checklists).map((c) => ({
        checklist_id: c.checklist_id,
        title: c.title,
        description: c.description,
        latest_version: c.latest_version,
        versions: Object.values(c.versions),
      }));
      sendJson(res, 200, {
        items,
        total: items.length,
        page: 1,
        page_size: 20,
        total_pages: 1,
      });
      return;
    }
    if (method === "POST") {
      const body = await readJsonBody(req);
      const chkId = body?.checklist_id || `chk_${randomUUID().slice(0, 8)}`;
      const version = body.version || "1.0.0";
      if (!state.checklists[chkId]) {
        state.checklists[chkId] = {
          checklist_id: chkId,
          title: body.title,
          description: body.description || null,
          latest_version: version,
          versions: {},
        };
      }
      const verObj = {
        checklist_id: chkId,
        version,
        title: body.title,
        description: body.description || null,
        status: "draft",
        published_at: null,
        created_by: auth.account.user_id,
        created_at: new Date().toISOString(),
        rules: [],
      };
      state.checklists[chkId].versions[version] = verObj;
      sendJson(res, 201, verObj);
      return;
    }
  }

  const chkVerMatch = /^\/api\/v1\/admin\/checklists\/([^/]+)\/versions\/([^/]+)$/.exec(
    pathname,
  );
  if (chkVerMatch) {
    if (auth.account.role !== "ADMIN") {
      sendError(res, 403, "FORBIDDEN", "Administrator access required.");
      return;
    }
    const chkId = decodeURIComponent(chkVerMatch[1]);
    const ver = decodeURIComponent(chkVerMatch[2]);
    const verObj = state.checklists[chkId]?.versions[ver];
    if (!verObj) {
      sendError(res, 404, "NOT_FOUND", "Checklist version not found.");
      return;
    }
    if (method === "GET") {
      sendJson(res, 200, verObj);
      return;
    }
    if (method === "PATCH") {
      if (verObj.status === "published") {
        sendError(res, 409, "CHECKLIST_IMMUTABLE", "Published checklist cannot be edited.");
        return;
      }
      const body = await readJsonBody(req);
      if (body?.title) verObj.title = body.title;
      if ("description" in (body || {})) verObj.description = body.description;
      sendJson(res, 200, verObj);
      return;
    }
  }

  const chkRulesMatch = /^\/api\/v1\/admin\/checklists\/([^/]+)\/versions\/([^/]+)\/rules$/.exec(
    pathname,
  );
  if (method === "POST" && chkRulesMatch) {
    if (auth.account.role !== "ADMIN") {
      sendError(res, 403, "FORBIDDEN", "Administrator access required.");
      return;
    }
    const verObj =
      state.checklists[decodeURIComponent(chkRulesMatch[1])]?.versions[
        decodeURIComponent(chkRulesMatch[2])
      ];
    if (!verObj) {
      sendError(res, 404, "NOT_FOUND", "Checklist version not found.");
      return;
    }
    if (verObj.status === "published") {
      sendError(res, 409, "CHECKLIST_IMMUTABLE", "Published checklist is immutable.");
      return;
    }
    const body = await readJsonBody(req);
    const rule = {
      ...body,
      reference_image_id: null,
      reference_image_url: null,
    };
    verObj.rules.push(rule);
    sendJson(res, 201, rule);
    return;
  }

  const chkRuleActionMatch = /^\/api\/v1\/admin\/checklists\/([^/]+)\/versions\/([^/]+)\/rules\/([^/]+)$/.exec(
    pathname,
  );
  if (chkRuleActionMatch) {
    if (auth.account.role !== "ADMIN") {
      sendError(res, 403, "FORBIDDEN", "Administrator access required.");
      return;
    }
    const verObj =
      state.checklists[decodeURIComponent(chkRuleActionMatch[1])]?.versions[
        decodeURIComponent(chkRuleActionMatch[2])
      ];
    const rId = decodeURIComponent(chkRuleActionMatch[3]);
    if (!verObj) {
      sendError(res, 404, "NOT_FOUND", "Checklist version not found.");
      return;
    }
    if (verObj.status === "published") {
      sendError(res, 409, "CHECKLIST_IMMUTABLE", "Published checklist is immutable.");
      return;
    }
    const idx = verObj.rules.findIndex((r) => r.rule_id === rId);
    if (idx === -1) {
      sendError(res, 404, "NOT_FOUND", "Rule not found.");
      return;
    }
    if (method === "PATCH") {
      const body = await readJsonBody(req);
      verObj.rules[idx] = { ...verObj.rules[idx], ...body };
      sendJson(res, 200, verObj.rules[idx]);
      return;
    }
    if (method === "DELETE") {
      verObj.rules.splice(idx, 1);
      res.writeHead(204);
      res.end();
      return;
    }
  }

  const chkRefUploadMatch = /^\/api\/v1\/admin\/checklists\/([^/]+)\/versions\/([^/]+)\/rules\/([^/]+)\/reference-image$/.exec(
    pathname,
  );
  if (method === "POST" && chkRefUploadMatch) {
    if (auth.account.role !== "ADMIN") {
      sendError(res, 403, "FORBIDDEN", "Administrator access required.");
      return;
    }
    const verObj =
      state.checklists[decodeURIComponent(chkRefUploadMatch[1])]?.versions[
        decodeURIComponent(chkRefUploadMatch[2])
      ];
    const rId = decodeURIComponent(chkRefUploadMatch[3]);
    const rule = verObj?.rules.find((r) => r.rule_id === rId);
    if (!verObj || !rule) {
      sendError(res, 404, "NOT_FOUND", "Rule not found.");
      return;
    }
    if (verObj.status === "published") {
      sendError(res, 409, "CHECKLIST_IMMUTABLE", "Published checklist is immutable.");
      return;
    }
    const buf = await readRawBody(req);
    const parsed = parseMultipart(buf, req.headers["content-type"]);
    const filePart = parsed?.file;
    if (!filePart || !filePart.bytes?.length) {
      sendError(res, 400, "INVALID_FILE", "Missing reference image file.");
      return;
    }
    const refId = `ref_${randomUUID().slice(0, 8)}`;
    state.referenceImages[refId] = {
      reference_image_id: refId,
      media_type: filePart.mediaType === "image/png" ? "image/png" : "image/jpeg",
      bytes: filePart.bytes,
    };
    rule.reference_image_id = refId;
    rule.reference_image_url = `/api/v1/reference-images/${refId}/file`;
    sendJson(res, 201, { reference_image_id: refId });
    return;
  }

  const chkPublishMatch = /^\/api\/v1\/admin\/checklists\/([^/]+)\/versions\/([^/]+)\/(publish|clone)$/.exec(
    pathname,
  );
  if (method === "POST" && chkPublishMatch) {
    if (auth.account.role !== "ADMIN") {
      sendError(res, 403, "FORBIDDEN", "Administrator access required.");
      return;
    }
    const chkId = decodeURIComponent(chkPublishMatch[1]);
    const ver = decodeURIComponent(chkPublishMatch[2]);
    const action = chkPublishMatch[3];
    const chk = state.checklists[chkId];
    const verObj = chk?.versions[ver];
    if (!chk || !verObj) {
      sendError(res, 404, "NOT_FOUND", "Checklist version not found.");
      return;
    }
    if (action === "publish") {
      if (verObj.rules.length === 0) {
        sendError(res, 409, "NO_RULES", "Checklist requires at least 1 rule.");
        return;
      }
      if (verObj.rules.some((r) => r.reference_image_required && !r.reference_image_id)) {
        sendError(res, 409, "MISSING_REFERENCE", "Upload required reference images first.");
        return;
      }
      verObj.status = "published";
      verObj.published_at = new Date().toISOString();
      sendJson(res, 200, verObj);
      return;
    }
    const body = await readJsonBody(req);
    const nextVer = (body?.new_version || "").trim();
    if (!nextVer || chk.versions[nextVer]) {
      sendError(res, 409, "DUPLICATE_VERSION", "Provide a unique target version.");
      return;
    }
    const cloned = {
      ...structuredClone(verObj),
      version: nextVer,
      status: "draft",
      published_at: null,
      created_at: new Date().toISOString(),
    };
    chk.versions[nextVer] = cloned;
    chk.latest_version = nextVer;
    sendJson(res, 201, cloned);
    return;
  }

  // Private Reference Image Stream
  const refFileMatch = /^\/api\/v1\/reference-images\/([^/]+)\/file$/.exec(
    pathname,
  );
  if (method === "GET" && refFileMatch) {
    const refId = decodeURIComponent(refFileMatch[1]);
    const ref = state.referenceImages[refId];
    if (!ref) {
      sendError(res, 404, "NOT_FOUND", "Reference image not found.");
      return;
    }
    res.writeHead(200, {
      "Content-Type": ref.media_type,
      "Cache-Control": "private, no-store",
      "X-Content-Type-Options": "nosniff",
    });
    res.end(ref.bytes);
    return;
  }

  // Audits list / create
  if (pathname === "/api/v1/audits") {
    if (method === "GET") {
      const status = reqUrl.searchParams.get("status") || "";
      const outletId = reqUrl.searchParams.get("outlet_id") || "";
      const auditorId = reqUrl.searchParams.get("auditor_id") || "";
      const overdueOnly = reqUrl.searchParams.get("overdue_only") === "true";
      const search = (reqUrl.searchParams.get("search") || "").trim().toLowerCase();
      const page = Number(reqUrl.searchParams.get("page") || "1");
      const pageSize = Number(reqUrl.searchParams.get("page_size") || "20");

      let list = Object.values(state.audits)
        .filter((a) => canAccessAudit(a, auth.account))
        .map(buildAuditSummary);

      if (status) list = list.filter((a) => a.status === status);
      if (outletId) list = list.filter((a) => a.outlet_id === outletId);
      if (auditorId) list = list.filter((a) => a.assigned_auditor_user_id === auditorId);
      if (overdueOnly) list = list.filter((a) => a.is_overdue);
      if (search) {
        list = list.filter((a) =>
          `${a.audit_id} ${a.outlet_name} ${a.outlet_code || ""}`
            .toLowerCase()
            .includes(search),
        );
      }

      const total = list.length;
      const totalPages = Math.max(1, Math.ceil(total / pageSize));
      const items = list.slice((page - 1) * pageSize, page * pageSize);
      sendJson(res, 200, {
        items,
        total,
        page,
        page_size: pageSize,
        total_pages: totalPages,
      });
      return;
    }
    if (method === "POST") {
      if (auth.account.role !== "ADMIN") {
        sendError(res, 403, "FORBIDDEN", "Only administrators can assign audits.");
        return;
      }
      const body = await readJsonBody(req);
      const outlet = state.outlets[body?.outlet_id];
      const ver =
        state.checklists[body?.checklist_id]?.versions[body?.checklist_version];
      const auditor = state.accounts[body?.assigned_auditor_user_id];
      if (!outlet || outlet.status !== "active") {
        sendError(res, 422, "INVALID_OUTLET", "Active outlet required.");
        return;
      }
      if (!ver || ver.status !== "published") {
        sendError(res, 409, "UNPUBLISHED_CHECKLIST", "Published checklist required.");
        return;
      }
      if (!auditor || auditor.role !== "AUDITOR" || auditor.status !== "active") {
        sendError(res, 422, "INVALID_AUDITOR", "Active auditor required.");
        return;
      }
      if (outlet.assigned_dealer_user_id === auditor.user_id) {
        sendError(res, 422, "AUDITOR_CONFLICT", "Auditor cannot match outlet dealer.");
        return;
      }
      const audId = `aud_${randomUUID().slice(0, 8)}`;
      const newAudit = {
        audit_id: audId,
        outlet_id: outlet.outlet_id,
        checklist_id: body.checklist_id,
        checklist_version: body.checklist_version,
        assigned_auditor_user_id: auditor.user_id,
        status: "assigned",
        due_at: body.due_at,
        active_retake_due_at: null,
        rules: structuredClone(ver.rules),
        draft: {
          audit_id: audId,
          submission_id: null,
          submission_version: null,
          rule_evidence_map: {},
          na_requests: [],
          updated_at: null,
        },
        submissions: [],
        findings: {},
        decisions: {},
        decision_history: {},
        retakes: [],
        events: [
          {
            event_id: `evt_${randomUUID().slice(0, 8)}`,
            audit_id: audId,
            actor_user_id: auth.account.user_id,
            actor_name: auth.account.full_name,
            actor_role: "ADMIN",
            event_type: "audit_assigned",
            summary: `Assigned ${ver.title} v${ver.version}`,
            payload: null,
            created_at: new Date().toISOString(),
          },
        ],
        summary_note: null,
      };
      state.audits[audId] = newAudit;
      sendJson(res, 201, buildAuditDetail(newAudit, auth.account.role));
      return;
    }
  }

  // Single audit detail & subroutes
  const auditDetailMatch = /^\/api\/v1\/audits\/([^/]+)$/.exec(pathname);
  if (method === "GET" && auditDetailMatch) {
    const aud = state.audits[decodeURIComponent(auditDetailMatch[1])];
    if (!aud) {
      sendError(res, 404, "NOT_FOUND", "Audit not found.");
      return;
    }
    if (!canAccessAudit(aud, auth.account)) {
      sendError(res, 403, "FORBIDDEN", "You are not authorized for this audit.");
      return;
    }
    sendJson(res, 200, buildAuditDetail(aud, auth.account.role));
    return;
  }

  const auditHistoryMatch = /^\/api\/v1\/audits\/([^/]+)\/history$/.exec(pathname);
  if (method === "GET" && auditHistoryMatch) {
    const aud = state.audits[decodeURIComponent(auditHistoryMatch[1])];
    if (!aud || !canAccessAudit(aud, auth.account)) {
      sendError(res, 403, "FORBIDDEN", "Not authorized for audit history.");
      return;
    }
    sendJson(res, 200, { events: aud.events });
    return;
  }

  const auditDeadlineMatch = /^\/api\/v1\/audits\/([^/]+)\/deadline$/.exec(pathname);
  if (method === "PATCH" && auditDeadlineMatch) {
    if (auth.account.role !== "ADMIN") {
      sendError(res, 403, "FORBIDDEN", "Admin only.");
      return;
    }
    const aud = state.audits[decodeURIComponent(auditDeadlineMatch[1])];
    const body = await readJsonBody(req);
    if (!aud || !body?.reason?.trim()) {
      sendError(res, 422, "INVALID_INPUT", "Audit and reason required.");
      return;
    }
    aud.due_at = body.due_at;
    aud.events.push({
      event_id: `evt_${randomUUID().slice(0, 8)}`,
      audit_id: aud.audit_id,
      actor_user_id: auth.account.user_id,
      actor_name: auth.account.full_name,
      actor_role: "ADMIN",
      event_type: "deadline_revised",
      summary: `Deadline revised: ${body.reason.trim()}`,
      payload: null,
      created_at: new Date().toISOString(),
    });
    sendJson(res, 200, buildAuditDetail(aud, "ADMIN"));
    return;
  }

  const auditReassignMatch = /^\/api\/v1\/audits\/([^/]+)\/reassign-auditor$/.exec(
    pathname,
  );
  if (method === "POST" && auditReassignMatch) {
    if (auth.account.role !== "ADMIN") {
      sendError(res, 403, "FORBIDDEN", "Admin only.");
      return;
    }
    const aud = state.audits[decodeURIComponent(auditReassignMatch[1])];
    const body = await readJsonBody(req);
    const nextAud = state.accounts[body?.assigned_auditor_user_id];
    if (!aud || !nextAud || nextAud.role !== "AUDITOR" || !body?.reason?.trim()) {
      sendError(res, 422, "INVALID_INPUT", "Valid auditor and reason required.");
      return;
    }
    aud.assigned_auditor_user_id = nextAud.user_id;
    aud.events.push({
      event_id: `evt_${randomUUID().slice(0, 8)}`,
      audit_id: aud.audit_id,
      actor_user_id: auth.account.user_id,
      actor_name: auth.account.full_name,
      actor_role: "ADMIN",
      event_type: "auditor_reassigned",
      summary: `Reassigned to ${nextAud.full_name}: ${body.reason.trim()}`,
      payload: null,
      created_at: new Date().toISOString(),
    });
    sendJson(res, 200, buildAuditDetail(aud, "ADMIN"));
    return;
  }

  // Dealer draft
  const draftMatch = /^\/api\/v1\/audits\/([^/]+)\/draft$/.exec(pathname);
  if (draftMatch) {
    const aud = state.audits[decodeURIComponent(draftMatch[1])];
    if (!aud || auth.account.role !== "DEALER" || !canAccessAudit(aud, auth.account)) {
      sendError(res, 403, "FORBIDDEN", "Assigned dealer only.");
      return;
    }
    if (method === "GET") {
      const evIds = Object.values(aud.draft.rule_evidence_map).flat();
      const evidenceItems = evIds
        .map((id) => state.evidenceFiles[id])
        .filter(Boolean)
        .map(stripBytes);
      sendJson(res, 200, { ...aud.draft, evidence_items: evidenceItems });
      return;
    }
    if (method === "PUT") {
      const body = await readJsonBody(req);
      const prevNaMap = new Map(
        (aud.draft.na_requests || []).map((n) => [n.rule_id, n]),
      );
      aud.draft.rule_evidence_map = body?.rule_evidence_map || {};
      aud.draft.na_requests = (body?.na_requests || []).map((n) => {
        const prev = prevNaMap.get(n.rule_id);
        return {
          ...n,
          status:
            prev && prev.reason === n.reason && prev.status
              ? prev.status
              : "pending",
        };
      });
      aud.draft.updated_at = new Date().toISOString();
      if (aud.status === "assigned") {
        aud.status = "in_progress";
      }
      sendJson(res, 200, { ...aud.draft, evidence_items: [] });
      return;
    }
  }

  // Dealer evidence upload
  const evUploadMatch = /^\/api\/v1\/audits\/([^/]+)\/evidence$/.exec(pathname);
  if (method === "POST" && evUploadMatch) {
    const aud = state.audits[decodeURIComponent(evUploadMatch[1])];
    if (!aud || auth.account.role !== "DEALER" || !canAccessAudit(aud, auth.account)) {
      sendError(res, 403, "FORBIDDEN", "Only the assigned dealer can upload evidence.");
      return;
    }
    const buf = await readRawBody(req);
    const parsed = parseMultipart(buf, req.headers["content-type"]);
    const filePart = parsed?.file;
    const ruleId = typeof parsed?.rule_id === "string" ? parsed.rule_id.trim() : "";
    if (!filePart || !ruleId) {
      sendError(res, 422, "INVALID_UPLOAD", "file and rule_id are required.");
      return;
    }
    if (
      filePart.mediaType !== "image/jpeg" &&
      filePart.mediaType !== "image/png"
    ) {
      sendError(res, 415, "UNSUPPORTED_MEDIA", "Only JPEG and PNG allowed.");
      return;
    }
    const evId = `ev_${randomUUID().slice(0, 8)}`;
    const warnings = filePart.filename.toLowerCase().includes("dark")
      ? [
          {
            code: "too_dark",
            severity: "warning",
            guidance: "Retake the photograph with better lighting.",
          },
        ]
      : [];
    const record = {
      evidence_id: evId,
      audit_id: aud.audit_id,
      rule_id: ruleId,
      uploaded_by: auth.account.user_id,
      media_type: filePart.mediaType,
      byte_size: filePart.bytes.length,
      private_url: `/api/v1/evidence/${evId}/file`,
      quality_warnings: warnings,
      uploaded_at: new Date().toISOString(),
      submission_id: null,
      submission_version: null,
      original_filename: filePart.filename,
      bytes: filePart.bytes,
    };
    state.evidenceFiles[evId] = record;
    sendJson(res, 201, stripBytes(record));
    return;
  }

  // Dealer submission
  const submitMatch = /^\/api\/v1\/audits\/([^/]+)\/submissions$/.exec(pathname);
  if (method === "POST" && submitMatch) {
    const aud = state.audits[decodeURIComponent(submitMatch[1])];
    if (!aud || auth.account.role !== "DEALER" || !canAccessAudit(aud, auth.account)) {
      sendError(res, 403, "FORBIDDEN", "Only the assigned dealer can submit.");
      return;
    }
    await readJsonBody(req);
    const nextVer = aud.submissions.length + 1;
    const subId = `sub_${randomUUID().slice(0, 8)}`;
    const subType = aud.status === "retake_requested" ? "retake" : "initial";
    const jobIds = aud.rules.map(() => `job_${randomUUID().slice(0, 8)}`);
    const subRecord = {
      submission_id: subId,
      audit_id: aud.audit_id,
      submission_version: nextVer,
      submission_type: subType,
      status: subType === "retake" ? "resubmitted" : "submitted",
      submitted_at: new Date().toISOString(),
      analysis_job_ids: jobIds,
      processing_status: "completed",
      rule_evidence_map: structuredClone(aud.draft.rule_evidence_map),
    };
    aud.submissions.push(subRecord);
    aud.status = subType === "retake" ? "resubmitted" : "submitted";

    // Resolve open retakes into resubmitted and clear stale current_decision on retaken rules
    for (const rk of aud.retakes) {
      if (rk.status === "open") {
        rk.status = "resubmitted";
        rk.resolved_submission_id = subId;
        delete aud.decisions[rk.rule_id];
        const na = (aud.draft.na_requests || []).find((n) => n.rule_id === rk.rule_id);
        if (na && na.status === "rejected") {
          na.status = "pending";
        }
      }
    }
    aud.active_retake_due_at = null;

    // Create stub findings for each rule's latest evidence
    aud.rules.forEach((rule, i) => {
      const evs = subRecord.rule_evidence_map[rule.rule_id] || [];
      if (evs.length > 0) {
        aud.findings[rule.rule_id] = {
          finding_id: `fnd_${randomUUID().slice(0, 8)}`,
          job_id: jobIds[i],
          audit_id: aud.audit_id,
          rule_id: rule.rule_id,
          submission_id: subId,
          submission_version: nextVer,
          evidence_ids: evs,
          processing_status: "completed",
          proposed_outcome: "pass",
          observation: `Advisory check completed for ${rule.title}.`,
          bounding_regions: [
            {
              evidence_id: evs[0],
              label: "Inspected zone",
              x_min: 0.1,
              y_min: 0.15,
              x_max: 0.85,
              y_max: 0.85,
            },
          ],
          quality_warnings: [],
          advisory_only: true,
          model_name: "gemini-3.5-flash-lite",
          prompt_version: "b2-v1.0",
          completed_at: new Date().toISOString(),
        };
      }
    });

    aud.events.push({
      event_id: `evt_${randomUUID().slice(0, 8)}`,
      audit_id: aud.audit_id,
      actor_user_id: auth.account.user_id,
      actor_name: auth.account.full_name,
      actor_role: "DEALER",
      event_type: subType === "retake" ? "retake_submitted" : "submission_created",
      summary: `Submitted ${subType} package v${nextVer}`,
      payload: null,
      created_at: subRecord.submitted_at,
    });

    sendJson(res, 202, {
      submission_id: subRecord.submission_id,
      audit_id: aud.audit_id,
      submission_version: subRecord.submission_version,
      submission_type: subRecord.submission_type,
      status: subRecord.status,
      submitted_at: subRecord.submitted_at,
      analysis_job_ids: subRecord.analysis_job_ids,
      processing_status: "pending",
    });
    return;
  }

  // Private evidence binary stream
  const evFileMatch = /^\/api\/v1\/evidence\/([^/]+)\/file$/.exec(pathname);
  if (method === "GET" && evFileMatch) {
    const evId = decodeURIComponent(evFileMatch[1]);
    const rec = state.evidenceFiles[evId];
    if (!rec) {
      sendError(res, 404, "NOT_FOUND", "Evidence not found.");
      return;
    }
    const aud = state.audits[rec.audit_id];
    if (!aud || !canAccessAudit(aud, auth.account)) {
      sendError(res, 403, "FORBIDDEN", "Not authorized to view private evidence.");
      return;
    }
    res.writeHead(200, {
      "Content-Type": rec.media_type,
      "Cache-Control": "private, no-store",
      "X-Content-Type-Options": "nosniff",
    });
    res.end(rec.bytes);
    return;
  }

  // Auditor Review Workspace
  const reviewMatch = /^\/api\/v1\/audits\/([^/]+)\/review$/.exec(pathname);
  if (method === "GET" && reviewMatch) {
    const aud = state.audits[decodeURIComponent(reviewMatch[1])];
    if (!aud) {
      sendError(res, 404, "NOT_FOUND", "Audit not found.");
      return;
    }
    if (
      auth.account.role === "DEALER" ||
      (auth.account.role === "AUDITOR" && !canAccessAudit(aud, auth.account))
    ) {
      sendError(res, 403, "FORBIDDEN", "Not authorized for review workspace.");
      return;
    }

    const latestSub =
      aud.submissions.length > 0
        ? aud.submissions[aud.submissions.length - 1]
        : null;
    const prevSubs = aud.submissions.slice(0, -1);

    const ruleEntries = aud.rules.map((rule) => {
      const curIds = latestSub
        ? latestSub.rule_evidence_map[rule.rule_id] || []
        : [];
      const histIds = prevSubs.flatMap(
        (s) => s.rule_evidence_map[rule.rule_id] || [],
      );
      const mapMeta = (id) => {
        const rec = state.evidenceFiles[id];
        return rec ? stripBytes(rec) : null;
      };
      const naReq =
        aud.draft.na_requests.find((n) => n.rule_id === rule.rule_id) || null;
      const finding = aud.findings[rule.rule_id] || null;
      const curDec = aud.decisions[rule.rule_id] || null;
      const decHist = aud.decision_history[rule.rule_id] || [];
      const ruleRetakes = aud.retakes.filter((r) => r.rule_id === rule.rule_id);

      return {
        rule,
        current_submission_id: latestSub?.submission_id ?? null,
        current_submission_version: latestSub?.submission_version ?? null,
        current_evidence: curIds.map(mapMeta).filter(Boolean),
        historical_evidence: histIds
          .filter((id) => !curIds.includes(id))
          .map(mapMeta)
          .filter(Boolean),
        na_request: naReq,
        analysis_job: finding
          ? {
              job_id: finding.job_id,
              submission_id: finding.submission_id,
              submission_version: finding.submission_version,
              audit_id: aud.audit_id,
              rule_id: rule.rule_id,
              status: finding.processing_status,
              attempt_count: 1,
              max_attempts: 3,
            }
          : null,
        finding,
        current_decision: curDec,
        decision_history: decHist,
        retakes: ruleRetakes,
      };
    });

    const incompleteReasons = [];
    for (const r of ruleEntries) {
      if (r.retakes.some((rk) => rk.status === "open")) {
        incompleteReasons.push(`${r.rule.title} has an open retake.`);
      } else if (!r.current_decision?.final_outcome) {
        incompleteReasons.push(`${r.rule.title} needs a final decision.`);
      }
    }

    sendJson(res, 200, {
      audit: buildAuditDetail(aud, auth.account.role),
      submissions: aud.submissions.map((s) => ({
        submission_id: s.submission_id,
        submission_version: s.submission_version,
        submission_type: s.submission_type,
        submitted_at: s.submitted_at,
        evidence_items: Object.values(s.rule_evidence_map)
          .flat()
          .map((id) => {
            const rec = state.evidenceFiles[id];
            return rec ? stripBytes(rec) : null;
          })
          .filter(Boolean),
      })),
      rules: ruleEntries,
      can_complete_review:
        incompleteReasons.length === 0 &&
        ["submitted", "in_review", "resubmitted"].includes(aud.status),
      incomplete_reasons: incompleteReasons,
    });
    return;
  }

  // Finding endpoint (Dealer forbidden!)
  const findingMatch = /^\/api\/v1\/audits\/([^/]+)\/rules\/([^/]+)\/finding$/.exec(
    pathname,
  );
  if (method === "GET" && findingMatch) {
    const aud = state.audits[decodeURIComponent(findingMatch[1])];
    const rId = decodeURIComponent(findingMatch[2]);
    if (!aud) {
      sendError(res, 404, "NOT_FOUND", "Audit not found.");
      return;
    }
    if (
      auth.account.role === "DEALER" ||
      (auth.account.role === "AUDITOR" && !canAccessAudit(aud, auth.account))
    ) {
      sendError(res, 403, "FORBIDDEN", "Not authorized to inspect AI findings.");
      return;
    }
    const delay = state.findingDelayMsByRule[rId] || 0;
    if (delay > 0) {
      await new Promise((r) => setTimeout(r, delay));
    }
    const f = aud.findings[rId];
    if (!f) {
      sendError(res, 404, "NOT_FOUND", "Finding not yet available.");
      return;
    }
    sendJson(res, 200, f);
    return;
  }

  // Human decision endpoint
  const decisionMatch = /^\/api\/v1\/audits\/([^/]+)\/rules\/([^/]+)\/decision$/.exec(
    pathname,
  );
  if (method === "POST" && decisionMatch) {
    const aud = state.audits[decodeURIComponent(decisionMatch[1])];
    const rId = decodeURIComponent(decisionMatch[2]);
    if (!aud || auth.account.role !== "AUDITOR" || !canAccessAudit(aud, auth.account)) {
      sendError(res, 403, "FORBIDDEN", "Assigned auditor only.");
      return;
    }
    const body = await readJsonBody(req);
    const latestSub = aud.submissions[aud.submissions.length - 1];
    if (!latestSub) {
      sendError(res, 409, "NO_SUBMISSION", "No submission to decide.");
      return;
    }

    if (body.decision_type === "request_retake") {
      const retake = {
        retake_id: `rtk_${randomUUID().slice(0, 8)}`,
        audit_id: aud.audit_id,
        rule_id: rId,
        submission_id: latestSub.submission_id,
        requested_by: auth.account.user_id,
        requested_by_name: auth.account.full_name,
        reason: body.reason,
        retake_due_at: body.retake_due_at,
        status: "open",
        resolved_submission_id: null,
        created_at: new Date().toISOString(),
      };
      aud.retakes.push(retake);
      aud.status = "retake_requested";
      aud.active_retake_due_at = body.retake_due_at;
    } else if (aud.status === "submitted" || aud.status === "resubmitted") {
      aud.status = "in_review";
    }

    if (!aud.draft.na_requests) aud.draft.na_requests = [];
    const naReq = aud.draft.na_requests.find((n) => n.rule_id === rId);
    if (naReq && body.decision_type === "accept_na") {
      naReq.status = "accepted";
    } else if (naReq && body.decision_type === "reject_na") {
      naReq.status = "rejected";
    }
    if (body.decision_type === "request_retake" && naReq && naReq.status === "rejected") {
      // Allow dealer retake to replace rejected N/A with fresh evidence or updated status
    }

    const dec = {
      decision_id: `dec_${randomUUID().slice(0, 8)}`,
      audit_id: aud.audit_id,
      rule_id: rId,
      submission_id: latestSub.submission_id,
      submission_version: latestSub.submission_version,
      finding_id: aud.findings[rId]?.finding_id ?? null,
      decision_type: body.decision_type,
      final_outcome: body.final_outcome,
      reason: body.reason,
      linked_evidence_ids: body.linked_evidence_ids || [],
      decided_by: auth.account.user_id,
      decided_by_name: auth.account.full_name,
      decided_at: new Date().toISOString(),
      is_current: true,
    };
    aud.decisions[rId] = dec;
    if (!aud.decision_history[rId]) aud.decision_history[rId] = [];
    aud.decision_history[rId].push(dec);
    sendJson(res, 200, dec);
    return;
  }

  // Complete Review
  const completeMatch = /^\/api\/v1\/audits\/([^/]+)\/complete-review$/.exec(
    pathname,
  );
  if (method === "POST" && completeMatch) {
    const aud = state.audits[decodeURIComponent(completeMatch[1])];
    if (!aud || auth.account.role !== "AUDITOR" || !canAccessAudit(aud, auth.account)) {
      sendError(res, 403, "FORBIDDEN", "Assigned auditor only.");
      return;
    }
    const body = await readJsonBody(req);
    aud.status = "review_completed";
    aud.summary_note = body?.summary_note || null;
    aud.events.push({
      event_id: `evt_${randomUUID().slice(0, 8)}`,
      audit_id: aud.audit_id,
      actor_user_id: auth.account.user_id,
      actor_name: auth.account.full_name,
      actor_role: "AUDITOR",
      event_type: "review_completed",
      summary: "Audit review completed by auditor.",
      payload: null,
      created_at: new Date().toISOString(),
    });
    sendJson(res, 200, { status: "review_completed" });
    return;
  }

  sendError(res, 404, "NOT_FOUND", `Unhandled stub endpoint: ${method} ${pathname}`);
});

const port = Number(process.env.STUB_UPSTREAM_PORT || "8199");
server.listen(port, "127.0.0.1", () => {
  console.log(`Auditra test upstream listening on http://127.0.0.1:${port}`);
});
