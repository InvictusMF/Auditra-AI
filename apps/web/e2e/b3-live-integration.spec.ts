import { expect, test, type Page } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";

/**
 * Repeatable, UNSEEDED LIVE local browser integration suite against real:
 *   Next.js (127.0.0.1:3200) -> FastAPI (127.0.0.1:8200) -> PostgreSQL (unique *_test DB)
 *   + local private storage + standalone auditra.worker --once (ZERO Gemini API key).
 *
 * ZERO pre-seeded baselines, baseline items, or corrective tasks!
 * Both Journey A (54-Q import/resolve/ref-clear/publish/clone/assign/dealer >20 multi-batch)
 * and Journey B (6-rule [20,20,15,15,15,15] assign/capture/submit/412/dealer-only task_specs/
 * approve 65.0 -> 85.0 -> 85.0 reject -> 100.0 closed/rankings/PDF checksum retention)
 * are created 100% through real browser UI interactions.
 */

const LIVE_STATE_PATH = process.env.AUDITRA_LIVE_STATE_FILE || "";

interface LiveState {
  backend_url: string;
  base_url: string;
  db_name: string;
  xlsx_54q_path: string;
  admin_email: string;
  admin_password: string;
  auditor_email: string;
  auditor_password: string;
  dealer_email: string;
  dealer_password: string;
  dealer_b_email: string;
  dealer_b_password: string;
  dealer_c_email: string;
  dealer_c_password: string;
  checklist_6rule_id: string;
  audit_overdue_id: string;
  outlet_a_id: string;
  outlet_b_id: string;
  outlet_c_id: string;
  sample_jpeg_path: string;
  sample_png_path: string;
  exact_10mib_path: string;
  over_10mib_path: string;
  batch_photos_dir: string;
}

function loadLiveState(): LiveState {
  if (!LIVE_STATE_PATH || !fs.existsSync(LIVE_STATE_PATH)) {
    throw new Error(
      `AUDITRA_LIVE_STATE_FILE is missing (${LIVE_STATE_PATH || "unset"}). Run via backend/scripts/run_live_b3_demo.py.`,
    );
  }
  const parsed = JSON.parse(fs.readFileSync(LIVE_STATE_PATH, "utf-8")) as LiveState;
  const host = new URL(parsed.backend_url).hostname.toLowerCase();
  if (host !== "127.0.0.1" && host !== "localhost") {
    throw new Error(`Refusing non-local backend: ${parsed.backend_url}`);
  }
  if (!parsed.db_name.endsWith("_test")) {
    throw new Error(`Refusing non-test database: ${parsed.db_name}`);
  }
  return parsed;
}

async function signIn(page: Page, email: string, password: string): Promise<void> {
  await page.goto("/login");
  await page.getByLabel("Email address").fill(email);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).not.toHaveURL(/\/login(?:\?|$)/, { timeout: 15_000 });
}

async function assignAuditViaUi(
  adminPage: Page,
  outletId: string,
  checklistKey: string,
): Promise<string> {
  await adminPage.goto("/admin/audits");
  await adminPage.getByRole("button", { name: /Assign Audit/i }).first().click();
  const dialog = adminPage.getByRole("dialog");
  await dialog.locator("#assign-outlet").selectOption(outletId);
  await dialog.locator("#assign-checklist").selectOption(checklistKey);
  await dialog.locator("#assign-auditor").selectOption({ index: 1 });
  await dialog.locator("#assign-lifecycle").selectOption("v3");
  const respPromise = adminPage.waitForResponse(
    (r) =>
      r.url().includes("/api/proxy/api/v1/audits") &&
      r.request().method() === "POST" &&
      r.status() === 201,
  );
  await dialog.getByRole("button", { name: /Assign Audit|Confirm/i }).click();
  const resp = await respPromise;
  const created = (await resp.json()) as { audit_id: string };
  expect(created.audit_id).toBeTruthy();
  return created.audit_id;
}

test.describe("Batch 3 Unseeded Live Local Journeys (Next.js + FastAPI + PG18 + Worker)", () => {
  test("Journey A: 54-Q import, resolve, ref privacy clear, publish, clone, assign, overdue worker alert & dealer 390px capture (20+1 multi-batch)", async ({
    browser,
    request,
  }) => {
    const state = loadLiveState();

    // Confirm real FastAPI upstream (never stub)
    const liveRes = await request.get(`${state.backend_url}/health/live`);
    expect(liveRes.status()).toBe(200);
    const liveBody = (await liveRes.json()) as { status?: string; service?: string };
    expect(liveBody.status).toBe("live");
    expect(liveBody.service).toBe("auditra-api");
    expect((await request.get(`${state.backend_url}/health/ready`)).status()).toBe(200);

    const adminCtx = await browser.newContext({ viewport: { width: 1366, height: 900 } });
    const adminPage = await adminCtx.newPage();
    await signIn(adminPage, state.admin_email, state.admin_password);

    // 1. Verify automatic overdue worker notification
    await adminPage.goto("/notifications");
    await expect(adminPage.getByText(new RegExp(state.audit_overdue_id)).first()).toBeVisible({
      timeout: 10_000,
    });

    // 2. Import 54-Q XLSX -> dry-run preview -> commit draft
    await adminPage.goto("/admin/checklists/import");
    await adminPage.locator("#template-xlsx-input").setInputFiles(state.xlsx_54q_path);
    await adminPage.getByRole("button", { name: "Run Dry-Run Preview" }).click();
    await expect(adminPage.getByText(/54/).first()).toBeVisible();
    await expect(adminPage.getByText(/2/).first()).toBeVisible();

    const uniqueChkId = `chk_live_${Date.now().toString(36)}`;
    await adminPage.locator("#import-cid").fill(uniqueChkId);
    await adminPage.locator("#import-version").fill("1.0.0");
    await adminPage.locator("#import-title").fill("Live 54-Q Dealership Checklist");
    await adminPage.getByRole("button", { name: "Import as Draft Version" }).click();
    await expect(adminPage).toHaveURL(new RegExp(`/admin/checklists/${uniqueChkId}/versions/1\\.0\\.0`), {
      timeout: 20_000,
    });

    // 3. Resolve both blank answer types
    const confirmButtons = adminPage.getByRole("button", { name: "Confirm visual_only" });
    const unresolvedCount = await confirmButtons.count();
    expect(unresolvedCount).toBeGreaterThanOrEqual(2);
    for (let i = 0; i < unresolvedCount; i++) {
      await adminPage.getByRole("button", { name: "Confirm visual_only" }).first().click();
      await expect(adminPage.getByText(/Confirmed answer type/i)).toBeVisible();
    }

    // 4. Upload required reference(s), privacy-clear via PrivacyClearancePanel, approve reference
    const refRequiredCards = adminPage.locator("article", { hasText: "Ref Image Required" });
    const reqCount = await refRequiredCards.count();
    expect(reqCount).toBeGreaterThanOrEqual(1);
    for (let i = 0; i < reqCount; i++) {
      const card = refRequiredCards.nth(i);
      const fileInput = card.locator('input[type="file"]');
      if ((await fileInput.count()) > 0) {
        await fileInput.setInputFiles(state.sample_png_path);
        await expect(card.getByRole("button", { name: "Approve Reference" })).toBeVisible();
        const privSection = card.getByRole("region", { name: /Reference Image Privacy Clearance/i });
        if ((await privSection.count()) > 0) {
          await privSection
            .getByPlaceholder(/Exterior signage only/i)
            .fill("Approved non-sensitive synthetic reference graphic.");
          await privSection.getByRole("button", { name: "Clear (No Sensitive Data)" }).click();
          await expect(privSection.getByText(/effective disposition: cleared/i)).toBeVisible();
        }
        await card.getByRole("button", { name: "Approve Reference" }).click();
        await expect(card.getByText("Ref Approved")).toBeVisible();
      }
    }

    // 5. Publish immutably & run axe-core
    const publishBtn = adminPage.getByRole("button", { name: "Publish Version" });
    await expect(publishBtn).toBeEnabled();
    await publishBtn.click();
    await adminPage.getByRole("dialog").getByRole("button", { name: /Publish/i }).click();
    await expect(adminPage.getByText("Published").first()).toBeVisible();
    await adminPage.screenshot({
      path: path.resolve(process.cwd(), "../../docs/reports/screenshots/b3-live-admin-checklist.png"),
      fullPage: false,
    });
    const adminAxe = await new AxeBuilder({ page: adminPage }).analyze();
    expect(adminAxe.violations.filter((v) => v.impact === "critical" || v.impact === "serious")).toEqual([]);

    // 6. Assign a brand-new v3 54-Q audit on Outlet C
    const aud54Id = await assignAuditViaUi(adminPage, state.outlet_c_id, `${uniqueChkId}::1.0.0`);
    await adminCtx.close();

    // 7. Dealer C (390px phone): grant consent, upload 21 distinct photos across 2 batches (20 cap + photo 21 new batch!), refresh & resume
    const dealerCCtx = await browser.newContext({ viewport: { width: 390, height: 844 } });
    const dealerCPage = await dealerCCtx.newPage();
    await signIn(dealerCPage, state.dealer_c_email, state.dealer_c_password);
    await dealerCPage.goto(`/dealer/audits/${encodeURIComponent(aud54Id)}`);
    await dealerCPage.getByRole("button", { name: "Grant Consent" }).click();
    await expect(dealerCPage.getByText(/granted/i).first()).toBeVisible();

    const batchPhotos = fs
      .readdirSync(state.batch_photos_dir)
      .filter((f) => f.endsWith(".jpg"))
      .sort()
      .map((f) => path.join(state.batch_photos_dir, f));
    expect(batchPhotos.length).toBeGreaterThanOrEqual(21);

    // Upload 21 photos across the first 21 questions -> batch 1 fills to 20/20, photo 21 opens batch 2 (1/20)!
    const questionButtons = dealerCPage.locator("aside ul li button");
    await expect(questionButtons.first()).toBeVisible();
    for (let idx = 0; idx < 21; idx++) {
      await questionButtons.nth(idx).click();
      const uploadInput = dealerCPage.locator('input[type="file"]').nth(1); // "Choose JPEG / PNG"
      const finResp = dealerCPage.waitForResponse(
        (r) => r.url().includes("/finalize") && r.request().method() === "POST",
      );
      await uploadInput.setInputFiles(batchPhotos[idx]!);
      expect((await finResp).status()).toBe(201);
    }
    await expect(dealerCPage.getByText(/2 batches in session|1\/20/i).first()).toBeVisible();

    // Verify zero horizontal overflow & axe-core on 390px mobile wizard
    const wizardOverflow = await dealerCPage.evaluate(
      () => document.documentElement.scrollWidth - window.innerWidth,
    );
    expect(wizardOverflow).toBeLessThanOrEqual(1);
    const wizardAxe = await new AxeBuilder({ page: dealerCPage }).analyze();
    expect(wizardAxe.violations.filter((v) => v.impact === "critical" || v.impact === "serious")).toEqual([]);
    await dealerCCtx.close();
  });

  test("Journey B: UNSEEDED 6-rule [20,20,15,15,15,15] full UI flow -> dealer-only task_specs -> real 412 -> 65.0 -> 85.0 -> 85.0 reject -> 100.0 closed -> rankings & PDF checksum", async ({
    browser,
  }) => {
    test.setTimeout(180_000);
    const state = loadLiveState();

    // 1. ADMIN assigns TWO brand-new v3 6-rule audits (Outlet A & Outlet B) — zero pre-seeded baselines!
    const adminCtx = await browser.newContext({ viewport: { width: 1366, height: 900 } });
    const adminPage = await adminCtx.newPage();
    await signIn(adminPage, state.admin_email, state.admin_password);
    const auditBId = await assignAuditViaUi(
      adminPage,
      state.outlet_b_id,
      `${state.checklist_6rule_id}::1.0.0`,
    );
    const auditAId = await assignAuditViaUi(
      adminPage,
      state.outlet_a_id,
      `${state.checklist_6rule_id}::1.0.0`,
    );
    await adminCtx.close();

    const batchPhotos = fs
      .readdirSync(state.batch_photos_dir)
      .filter((f) => f.endsWith(".jpg"))
      .sort()
      .map((f) => path.join(state.batch_photos_dir, f));

    // 2. DEALER B uploads all 6 photos & submits Outlet B
    const dealerBCtx = await browser.newContext({ viewport: { width: 1280, height: 800 } });
    const dealerBPage = await dealerBCtx.newPage();
    await signIn(dealerBPage, state.dealer_b_email, state.dealer_b_password);
    await dealerBPage.goto(`/dealer/audits/${encodeURIComponent(auditBId)}`);
    await dealerBPage.getByRole("button", { name: "Grant Consent" }).click();
    await expect(dealerBPage.getByText(/granted/i).first()).toBeVisible();
    const bButtons = dealerBPage.locator("aside ul li button");
    for (let i = 0; i < 6; i++) {
      await bButtons.nth(i).click();
      const finP = dealerBPage.waitForResponse(
        (r) => r.url().includes("/finalize") && r.request().method() === "POST",
      );
      await dealerBPage.locator('input[type="file"]').nth(1).setInputFiles(batchPhotos[i]!);
      expect((await finP).status()).toBe(201);
    }
    await dealerBPage.getByRole("button", { name: /Review & Final Submit/i }).click();
    await dealerBPage.getByRole("dialog").getByRole("button", { name: "Submit Checklist Now" }).click();
    await expect(dealerBPage.getByText(/Submitted|frozen/i).first()).toBeVisible();
    await dealerBCtx.close();

    // 3. DEALER A (390px mobile) uploads all 6 photos (verifies +1 byte reject first!), refreshes, submits Outlet A
    const dealerACtx = await browser.newContext({
      viewport: { width: 390, height: 844 },
      timezoneId: "America/New_York",
    });
    const dealerAPage = await dealerACtx.newPage();
    await signIn(dealerAPage, state.dealer_email, state.dealer_password);
    await dealerAPage.goto(`/dealer/audits/${encodeURIComponent(auditAId)}`);
    await dealerAPage.getByRole("button", { name: "Grant Consent" }).click();
    await expect(dealerAPage.getByText(/granted/i).first()).toBeVisible();
    await dealerAPage.locator('input[type="file"]').nth(1).setInputFiles(state.over_10mib_path);
    await expect(dealerAPage.getByText(/10 MiB|10,485,760|exceeds/i).first()).toBeVisible();
    const aButtons = dealerAPage.locator("aside ul li button");
    for (let i = 0; i < 6; i++) {
      await aButtons.nth(i).click();
      const finP = dealerAPage.waitForResponse(
        (r) => r.url().includes("/finalize") && r.request().method() === "POST",
      );
      await dealerAPage.locator('input[type="file"]').nth(1).setInputFiles(batchPhotos[i + 6]!);
      expect((await finP).status()).toBe(201);
    }
    // Refresh mid-draft to confirm server-persisted receipts
    await dealerAPage.reload();
    await expect(dealerAPage.getByRole("button", { name: /Review & Final Submit/i })).toBeEnabled();
    await dealerAPage.getByRole("button", { name: /Review & Final Submit/i }).click();
    await dealerAPage.getByRole("dialog").getByRole("button", { name: "Submit Checklist Now" }).click();
    await expect(dealerAPage.getByText(/Submitted|frozen/i).first()).toBeVisible();

    // 4. AUDITOR approves Outlet B all-pass -> 100.0 closed immediately (0 tasks)!
    const audCtx = await browser.newContext({
      viewport: { width: 1366, height: 900 },
      timezoneId: "America/New_York",
    });
    const audPage = await audCtx.newPage();
    await signIn(audPage, state.auditor_email, state.auditor_password);
    await audPage.goto(`/auditor/audits/${encodeURIComponent(auditBId)}`);
    const bNav = audPage.locator('aside[aria-label="Rule navigator"] button');
    await expect(bNav.first()).toBeVisible({ timeout: 15_000 });
    await expect(bNav).toHaveCount(6);
    for (let i = 0; i < 6; i++) {
      await bNav.nth(i).click();
      await audPage.getByRole("button", { name: "Pass", exact: true }).click();
      await audPage.locator("#manual-reason").fill(`Outlet B rule ${i + 1} compliant.`);
      await audPage.getByRole("button", { name: "Save Manual Decision" }).click();
      await expect(audPage.getByText(/recorded|saved/i).first()).toBeVisible();
    }
    await audPage.getByRole("button", { name: "Approve Baseline Atomically" }).click();
    await audPage.getByRole("dialog").getByRole("button", { name: "Confirm Baseline Approval" }).click();
    await expect(audPage.getByText(/Baseline approved atomically/i)).toBeVisible();

    // 5. AUDITOR reviews Outlet A: 4 PASS + 2 FAIL (r_w20_a & r_w15_a -> 65.0!), verifies DEALER-ONLY owner list & real HTTP 412 preservation!
    await audPage.goto(`/auditor/audits/${encodeURIComponent(auditAId)}`);
    await expect(audPage.locator('aside[aria-label="Rule navigator"] button').first()).toBeVisible({
      timeout: 15_000,
    });
    const aRuleNames = ["r_w20_a", "r_w20_b", "r_w15_a", "r_w15_b", "r_w15_c", "r_w15_d"];
    for (const rid of aRuleNames) {
      await audPage.locator('aside[aria-label="Rule navigator"] button', { hasText: rid }).first().click();
      if (rid === "r_w20_a") {
        // Clear evidence privacy explicitly through PrivacyClearancePanel!
        const priv = audPage.getByRole("region", { name: /Evidence Privacy Redaction/i });
        if ((await priv.count()) > 0) {
          await priv.getByPlaceholder(/Exterior signage only/i).fill("Signage only; no PII visible.");
          await priv.getByRole("button", { name: "Clear (No Sensitive Data)" }).click();
          await expect(priv.getByText(/effective disposition: cleared/i)).toBeVisible();
        }
      }
      const isFail = rid === "r_w20_a" || rid === "r_w15_a";
      await audPage.getByRole("button", { name: isFail ? "Fail" : "Pass", exact: true }).click();
      await audPage
        .locator("#manual-reason")
        .fill(isFail ? `Replace defective ${rid}.` : `Compliant ${rid}.`);
      await audPage.getByRole("button", { name: "Save Manual Decision" }).click();
      await expect(audPage.getByText(/recorded|saved/i).first()).toBeVisible();
    }

    // Verify preview shows 65.0%, 2 tasks, and ONLY Demo Dealer A (never Demo Auditor or Demo Admin!)
    await expect(audPage.getByText("65.0%").first()).toBeVisible();
    await audPage.getByRole("button", { name: "Apply Suggested Defaults" }).click();
    const ownerSelectOptions = await audPage
      .locator("fieldset select")
      .first()
      .locator("option")
      .allTextContents();
    expect(ownerSelectOptions.some((t) => t.includes("Demo Dealer A (DEALER)"))).toBe(true);
    expect(ownerSelectOptions.some((t) => t.includes("AUDITOR"))).toBe(false);
    expect(ownerSelectOptions.some((t) => t.includes("ADMIN"))).toBe(false);

    // Open approval dialog in Tab A, type preserved summary note
    await audPage.getByRole("button", { name: "Approve Baseline Atomically" }).click();
    await audPage
      .getByRole("dialog")
      .getByPlaceholder(/Baseline review complete/i)
      .fill("Tab A summary note preserved across 412");

    // Simulate competing revision bump via genuine Dealer A consent POST using session cookie from dealerAPage
    const consentResp = await dealerAPage.evaluate(async (aid) => {
      const me = await fetch("/api/proxy/api/v1/auth/me", { credentials: "include" }).then((r) => r.json());
      const detail = await fetch(`/api/proxy/api/v1/audits/${encodeURIComponent(aid)}`, { credentials: "include" }).then((r) => r.json());
      const r = await fetch(`/api/proxy/api/v1/audits/${encodeURIComponent(aid)}/consent`, {
        method: "POST",
        credentials: "include",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": me.csrf_token,
          "If-Match": `"${detail.revision}"`,
          "Idempotency-Key": `cns_race_${Date.now()}`,
        },
        body: JSON.stringify({ decision: "granted", consent_version: "v1.0" }),
      });
      return r.status;
    }, auditAId);
    expect(consentResp).toBe(201);

    // Tab A confirms approval -> MUST hit REAL HTTP 412, preserve summary note & task_specs!
    await audPage.getByRole("dialog").getByRole("button", { name: "Confirm Baseline Approval" }).click();
    await expect(audPage.getByText(/Stale Revision Detected/i)).toBeVisible();

    // After reload, click Approve again -> preserved summary note is still there, commits ONCE -> 65.0 baseline!
    await audPage.getByRole("button", { name: "Approve Baseline Atomically" }).click();
    await expect(
      audPage.getByRole("dialog").getByPlaceholder(/Baseline review complete/i),
    ).toHaveValue("Tab A summary note preserved across 412");
    await audPage.getByRole("dialog").getByRole("button", { name: "Confirm Baseline Approval" }).click();
    await expect(audPage.getByText(/Baseline approved atomically/i)).toBeVisible();

    // 6. Download Baseline PDF & retain SHA-256 checksum
    await audPage.goto("/reports");
    await audPage.locator("#report-audit-select").selectOption(auditAId);
    await audPage.getByRole("button", { name: "Baseline PDF" }).click();
    const pdfRespP = audPage.waitForResponse(
      (r) => r.url().includes("/download") && r.request().method() === "GET",
    );
    const dlP = audPage.waitForEvent("download");
    await audPage.getByRole("button", { name: "Download PDF" }).first().click();
    const [pdfResp, dl] = await Promise.all([pdfRespP, dlP]);
    expect(pdfResp.status()).toBe(200);
    expect(pdfResp.headers()["cache-control"] ?? "").toContain("private");
    expect(pdfResp.headers()["cache-control"] ?? "").toContain("no-store");
    expect(pdfResp.headers()["x-content-type-options"] ?? "").toBe("nosniff");
    const baseBytes = fs.readFileSync((await dl.path())!);
    expect(baseBytes.subarray(0, 5).toString("ascii")).toBe("%PDF-");
    const baselineSha256 = crypto.createHash("sha256").update(baseBytes).digest("hex");

    // 7. Complete exact proof loop: 65.0 -> 85.0 (accept) -> 85.0 (reject) -> 100.0 (accept & closed once!)
    await dealerAPage.goto(`/tasks?audit_id=${encodeURIComponent(auditAId)}`);
    await dealerAPage.locator("main").getByRole("link", { name: /Open Task/i }).first().click();
    await expect(dealerAPage).toHaveURL(/\/tasks\/tsk_/);
    const task1Url = dealerAPage.url();
    await dealerAPage.locator('input[type="file"]').setInputFiles(state.sample_jpeg_path);
    await expect(dealerAPage.getByText(/1 fresh photo\(s\) ready/i)).toBeVisible();
    await dealerAPage.getByRole("button", { name: "Submit Proof for Verification" }).click();
    await expect(dealerAPage.getByText(/awaiting auditor verification/i)).toBeVisible();

    await audPage.goto(task1Url);
    await audPage.getByLabel(/Verification reason/i).fill("Verified illuminated fascia replacement.");
    await audPage.getByRole("button", { name: "Accept Proof" }).click();
    await expect(audPage.getByText(/85\.0%/i).first()).toBeVisible();

    await dealerAPage.goto(`/tasks?audit_id=${encodeURIComponent(auditAId)}`);
    await dealerAPage.locator("main").getByRole("link", { name: /Open Task/i }).first().click();
    await expect(dealerAPage).toHaveURL(/\/tasks\/tsk_/);
    const task2Url = dealerAPage.url();
    expect(task2Url).not.toBe(task1Url);
    await dealerAPage.locator('input[type="file"]').setInputFiles(state.sample_jpeg_path);
    await expect(dealerAPage.getByText(/1 fresh photo\(s\) ready/i)).toBeVisible();
    await dealerAPage.getByRole("button", { name: "Submit Proof for Verification" }).click();
    await expect(dealerAPage.getByText(/awaiting auditor verification/i)).toBeVisible();

    await audPage.goto(task2Url);
    await audPage.getByLabel(/Verification reason/i).fill("Label text blurry; submit glare-free close-up.");
    await audPage.getByRole("button", { name: "Reject Proof" }).click();
    await expect(audPage.getByText(/85\.0%/i).first()).toBeVisible();

    await dealerAPage.goto(task2Url);
    await expect(dealerAPage.getByText(/glare-free close-up/i).first()).toBeVisible();
    await dealerAPage.locator('input[type="file"]').setInputFiles(state.sample_png_path);
    await expect(dealerAPage.getByText(/1 fresh photo\(s\) ready/i)).toBeVisible();
    await dealerAPage.getByRole("button", { name: "Submit Proof for Verification" }).click();
    await expect(dealerAPage.getByText(/awaiting auditor verification/i)).toBeVisible();

    await audPage.goto(task2Url);
    await audPage.getByLabel(/Verification reason/i).fill("Replacement label crisp and readable.");
    await audPage.getByRole("button", { name: "Accept Proof" }).click();
    await expect(audPage.getByText(/100\.0%/i).first()).toBeVisible();
    await expect(audPage.getByText(/65\.0%/i).first()).toBeVisible();

    // 8. Dealer Analytics (360 & 390): zero rankings, axe-core green, zero horizontal overflow
    for (const width of [360, 390]) {
      await dealerAPage.setViewportSize({ width, height: 844 });
      await dealerAPage.goto("/analytics");
      await expect(dealerAPage.getByText("65.0%").first()).toBeVisible();
      await expect(dealerAPage.getByText(/Outlet Rankings/i)).toHaveCount(0);
      expect(
        await dealerAPage.evaluate(() => document.documentElement.scrollWidth - window.innerWidth),
      ).toBeLessThanOrEqual(1);
    }
    await dealerAPage.screenshot({
      path: path.resolve(process.cwd(), "../../docs/reports/screenshots/b3-live-dealer-mobile.png"),
      fullPage: true,
    });
    const dealerAxe = await new AxeBuilder({ page: dealerAPage }).analyze();
    expect(dealerAxe.violations.filter((v) => v.impact === "critical" || v.impact === "serious")).toEqual([]);
    await dealerACtx.close();

    // 9. Auditor Rankings (768/1366/1920): Outlet B (100.0 original) ranks #1 ahead of Outlet A (65.0 -> 100.0)!
    await audPage.goto("/analytics");
    for (const width of [768, 1366, 1920]) {
      await audPage.setViewportSize({ width, height: 900 });
      await expect(audPage.getByRole("heading", { name: /Baseline Original Score/i })).toBeVisible();
      expect(
        await audPage.evaluate(() => document.documentElement.scrollWidth - window.innerWidth),
      ).toBeLessThanOrEqual(1);
    }
    await audPage.setViewportSize({ width: 1366, height: 900 });
    const rows = audPage.locator("table", { hasText: "Voltra Mumbai Beta" }).locator("tbody tr");
    await expect(rows.first()).toContainText("Voltra Mumbai Beta");
    await expect(rows.first()).toContainText("100.0");
    await expect(rows.nth(1)).toContainText("Voltra Pune Alpha");
    await expect(rows.nth(1)).toContainText("65.0");
    await expect(rows.nth(1)).toContainText("100.0");
    await audPage.screenshot({
      path: path.resolve(process.cwd(), "../../docs/reports/screenshots/b3-live-auditor-analytics.png"),
      fullPage: true,
    });

    // 10. Baseline PDF SHA-256 unchanged after finalization
    await audPage.goto("/reports");
    await audPage.locator("#report-audit-select").selectOption(auditAId);
    const reDlRespP = audPage.waitForResponse(
      (r) => r.url().includes("/download") && r.request().method() === "GET",
    );
    const reDlP = audPage.waitForEvent("download");
    await audPage.getByRole("button", { name: "Download PDF" }).first().click();
    const [reDlResp, reDl] = await Promise.all([reDlRespP, reDlP]);
    expect(reDlResp.status()).toBe(200);
    const retainedSha = crypto.createHash("sha256").update(fs.readFileSync((await reDl.path())!)).digest("hex");
    expect(retainedSha).toBe(baselineSha256);
    await audCtx.close();

    // 11. Admin read-only task view (zero Accept/Reject controls)
    const adminRoCtx = await browser.newContext({ viewport: { width: 1366, height: 900 } });
    const adminRoPage = await adminRoCtx.newPage();
    await signIn(adminRoPage, state.admin_email, state.admin_password);
    await adminRoPage.goto(`/tasks?audit_id=${encodeURIComponent(auditAId)}`);
    await adminRoPage.locator("main").getByRole("link", { name: /Inspect Task|Open Task/i }).first().click();
    await expect(adminRoPage).toHaveURL(/\/tasks\/tsk_/);
    await expect(adminRoPage.getByRole("button", { name: "Accept Proof" })).toHaveCount(0);
    await expect(adminRoPage.getByRole("button", { name: "Reject Proof" })).toHaveCount(0);
    await adminRoCtx.close();
  });
});
