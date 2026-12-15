import assert from "node:assert/strict";
import { describe, it } from "node:test";
import {
  applyAuthFailure,
  applyAuthSuccess,
  createInitialAuthState,
  getRoleHomePath,
  resolvePostLoginPath,
} from "../src/lib/auth-state";
import type { AuthSessionState } from "../src/lib/contracts-b2";

const ADMIN_SESSION: AuthSessionState = {
  account: {
    user_id: "usr_admin",
    email: "admin@voltra.example",
    full_name: "Priya Sharma",
    role: "ADMIN",
    status: "active",
    outlet_id: null,
    outlet_name: null,
    created_at: null,
    updated_at: null,
    disabled_at: null,
  },
  csrf_token: "csrf_admin_1",
};

const DEALER_SESSION: AuthSessionState = {
  account: {
    user_id: "usr_dealer",
    email: "dealer@voltra.example",
    full_name: "Asha Mehta",
    role: "DEALER",
    status: "active",
    outlet_id: "out_1",
    outlet_name: "Voltra Sector 17",
    created_at: null,
    updated_at: null,
    disabled_at: null,
  },
  csrf_token: "csrf_dealer_1",
};

describe("Auth state machine and role redirects", () => {
  it("ignores stale hydration results when a newer login or logout generation exists", () => {
    let state = createInitialAuthState();
    assert.equal(state.status, "loading");

    // Generation 2 login completes first
    state = applyAuthSuccess(state, 2, ADMIN_SESSION);
    assert.equal(state.status, "authenticated");
    assert.equal(state.account?.user_id, "usr_admin");
    assert.equal(state.csrfToken, "csrf_admin_1");

    // Stale Generation 1 failure arrives later and must be ignored
    const afterStaleFail = applyAuthFailure(state, 1, false);
    assert.equal(afterStaleFail, state);
    assert.equal(afterStaleFail.status, "authenticated");
    assert.equal(afterStaleFail.csrfToken, "csrf_admin_1");
  });

  it("clears account and csrfToken cleanly on session expiry or logout", () => {
    let state = createInitialAuthState();
    state = applyAuthSuccess(state, 1, DEALER_SESSION);
    state = applyAuthFailure(state, 2, true);
    assert.equal(state.status, "unauthenticated");
    assert.equal(state.account, null);
    assert.equal(state.csrfToken, null);
    assert.equal(state.expiredReason, true);
  });

  it("maps role home paths and sanitizes post-login ?next= targets against open redirects and role mismatches", () => {
    assert.equal(getRoleHomePath("ADMIN"), "/admin");
    assert.equal(getRoleHomePath("DEALER"), "/dealer");
    assert.equal(getRoleHomePath("AUDITOR"), "/auditor");

    // Open redirect attempts must fall back to role home
    assert.equal(resolvePostLoginPath("DEALER", "https://evil.com"), "/dealer");
    assert.equal(resolvePostLoginPath("DEALER", "//evil.com/steal"), "/dealer");

    // Cross-role deep links fall back to user's own workspace
    assert.equal(resolvePostLoginPath("DEALER", "/admin/accounts"), "/dealer");
    assert.equal(resolvePostLoginPath("AUDITOR", "/dealer/audits/aud_1"), "/auditor");

    // Valid same-role or shared settings deep link is preserved
    assert.equal(
      resolvePostLoginPath("DEALER", "/dealer/audits/aud_1?tab=retake"),
      "/dealer/audits/aud_1?tab=retake",
    );
    assert.equal(
      resolvePostLoginPath("AUDITOR", "/settings/security"),
      "/settings/security",
    );
  });
});
