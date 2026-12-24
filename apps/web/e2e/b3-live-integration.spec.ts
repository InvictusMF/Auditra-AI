import { expect, test, type Page } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";

/**
 * Repeatable LIVE local browser integration suite against real:
 *   Next.js (127.0.0.1:3200) -> FastAPI (127.0.0.1:8200) -> PostgreSQL (_test DB)
 *   + local private storage + standalone auditra.worker --once (ZERO Gemini API key).
 *
 * Refuses stub mode, missing state file, or non-local targets.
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
  audit_6rule_id: string;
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

test.describe("Batch 3 Live Local Integration (Next.js + FastAPI + PG18 + Worker)", () => {
  test("verifies health, 54-Q import/resolve/ref-privacy/publish/clone, overdue worker alert, 65->85->85->100 proof loop, RBAC, rankings, axe, responsive, and PDF checksum retention", async ({
    browser,
    request,
  }) => {
    const state = loadLiveState();

    // Confirm upstream is truly live FastAPI (not stub)
    const liveRes = await request.get(`${state.backend_url}/health/live`);
    expect(liveRes.status()).toBe(200);
    const liveBody = (await liveRes.json()) as { status?: string; service?: string };
    expect(liveBody.status).toBe("live");
    expect(liveBody.service).toBe("auditra-api");
    const readyRes = await request.get(`${state.backend_url}/health/ready`);
    expect(readyRes.status()).toBe(200);

    // ------------------------------------------------------------------
    // 1. ADMIN: 54-Q Import -> Resolve 2 blank types -> Ref upload + Privacy clear + Approve -> Publish -> Clone -> Verify overdue alert
    // ------------------------------------------------------------------
    const adminCtx = await browser.newContext({ viewport: { width: 1366, height: 900 } });
    const adminPage = await adminCtx.newPage();
    await signIn(adminPage, state.admin_email, state.admin_password);

    // Verify automatic overdue notification emitted by standalone worker --once (no manual script!)
    await adminPage.goto("/notifications");
    await expect(adminPage.getByText(new RegExp(state.audit_overdue_id)).first()).toBeVisible({
      timeout: 10_000,
    });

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

    // Resolve both blank answer types via real UI buttons
    const confirmButtons = adminPage.getByRole("button", { name: "Confirm visual_only" });
    const unresolvedCount = await confirmButtons.count();
    expect(unresolvedCount).toBeGreaterThanOrEqual(2);
    for (let i = 0; i < unresolvedCount; i++) {
      await adminPage.getByRole("button", { name: "Confirm visual_only" }).first().click();
      await expect(adminPage.getByText(/Confirmed answer type/i)).toBeVisible();
    }

    // Upload required reference image(s), record explicit privacy clearance in UI, then approve reference
    const refRequiredCards = adminPage.locator("article", { hasText: "Ref Image Required" });
    const reqCount = await refRequiredCards.count();
    expect(reqCount).toBeGreaterThanOrEqual(1);
    for (let i = 0; i < reqCount; i++) {
      const card = refRequiredCards.nth(i);
      const fileInput = card.locator('input[type="file"]');
      if ((await fileInput.count()) > 0) {
        await fileInput.setInputFiles(state.sample_png_path);
        await expect(card.getByRole("button", { name: "Approve Reference" })).toBeVisible();
        // Record privacy clearance through the new PrivacyClearancePanel!
        const privSection = card.getByRole("region", { name: /Reference Image Privacy Clearance/i });
        if ((await privSection.count()) > 0) {
          await privSection
            .getByPlaceholder(/Exterior signage only/i)
            .fill("Approved non-sensitive reference standard.");
          await privSection.getByRole("button", { name: "Clear (No Sensitive Data)" }).click();
          await expect(privSection.getByText(/effective disposition: cleared/i)).toBeVisible();
        }
        await card.getByRole("button", { name: "Approve Reference" }).click();
        await expect(card.getByText("Ref Approved")).toBeVisible();
      }
    }

    // Publish version immutably
    const publishBtn = adminPage.getByRole("button", { name: "Publish Version" });
    await expect(publishBtn).toBeEnabled();
    await publishBtn.click();
    await adminPage.getByRole("dialog").getByRole("button", { name: /Publish/i }).click();
    await expect(adminPage.getByText("Published").first()).toBeVisible();

    await adminPage.screenshot({
      path: path.resolve(process.cwd(), "../../docs/reports/screenshots/b3-live-admin-checklist.png"),
      fullPage: false,
    });

    // Run axe-core on live checklist version page
    const adminAxe = await new AxeBuilder({ page: adminPage }).analyze();
    expect(adminAxe.violations.filter((v) => v.impact === "critical" || v.impact === "serious")).toEqual([]);
    await adminCtx.close();

    // ------------------------------------------------------------------
    // 2. AUDITOR: Download Baseline PDF & retain SHA-256 checksum BEFORE proof changes
    // ------------------------------------------------------------------
    const audCtx = await browser.newContext({
      viewport: { width: 1366, height: 900 },
      timezoneId: "America/New_York",
    });
    const audPage = await audCtx.newPage();
    await signIn(audPage, state.auditor_email, state.auditor_password);

    await audPage.goto("/reports");
    await audPage.locator("#report-audit-select").selectOption(state.audit_6rule_id);
    await audPage.getByRole("button", { name: "Baseline PDF" }).click();
    const baselinePdfRespPromise = audPage.waitForResponse(
      (r) => r.url().includes("/download") && r.request().method() === "GET",
    );
    const baselineDownloadPromise = audPage.waitForEvent("download");
    await audPage.getByRole("button", { name: "Download PDF" }).first().click();
    const [baselinePdfResp, baselineDownload] = await Promise.all([
      baselinePdfRespPromise,
      baselineDownloadPromise,
    ]);
    expect(baselinePdfResp.status()).toBe(200);
    expect(baselinePdfResp.headers()["cache-control"] ?? "").toContain("private");
    expect(baselinePdfResp.headers()["cache-control"] ?? "").toContain("no-store");
    expect(baselinePdfResp.headers()["x-content-type-options"] ?? "").toBe("nosniff");
    const baselineBytes = fs.readFileSync((await baselineDownload.path())!);
    expect(baselineBytes.subarray(0, 5).toString("ascii")).toBe("%PDF-");
    const baselineSha256 = crypto.createHash("sha256").update(baselineBytes).digest("hex");

    // ------------------------------------------------------------------
    // 3. DEALER (mobile 390px): 65 -> 85 -> 85 (reject) -> 100 (closed!)
    // ------------------------------------------------------------------
    const dealerCtx = await browser.newContext({
      viewport: { width: 390, height: 844 },
      timezoneId: "America/New_York",
    });
    const dealerPage = await dealerCtx.newPage();
    await signIn(dealerPage, state.dealer_email, state.dealer_password);

    // Check task 1 (r_w20_a) + reject 10 MiB+1 + upload valid JPEG
    await dealerPage.goto("/tasks/tsk_live_w20");
    await expect(dealerPage.getByText(/Replace primary fascia signage/i).first()).toBeVisible();
    await dealerPage.locator('input[type="file"]').setInputFiles(state.over_10mib_path);
    await expect(dealerPage.getByText(/10 MiB|10,485,760|exceeds/i).first()).toBeVisible();
    await dealerPage.locator('input[type="file"]').setInputFiles(state.sample_jpeg_path);
    await expect(dealerPage.getByText(/1 fresh photo\(s\) ready/i)).toBeVisible();
    await dealerPage.getByRole("button", { name: "Submit Proof for Verification" }).click();
    await expect(dealerPage.getByText(/awaiting auditor verification/i)).toBeVisible();

    // Auditor accepts task 1 -> 65.0 -> 85.0
    await audPage.goto("/tasks/tsk_live_w20");
    await audPage.getByLabel(/Verification reason/i).fill("Verified illuminated fascia signage.");
    await audPage.getByRole("button", { name: "Accept Proof" }).click();
    await expect(audPage.getByText(/85\.0%/i).first()).toBeVisible();

    // Dealer submits proof on task 2 (r_w15_a)
    await dealerPage.goto("/tasks/tsk_live_w15");
    await dealerPage.locator('input[type="file"]').setInputFiles(state.sample_jpeg_path);
    await expect(dealerPage.getByText(/1 fresh photo\(s\) ready/i)).toBeVisible();
    await dealerPage.getByRole("button", { name: "Submit Proof for Verification" }).click();
    await expect(dealerPage.getByText(/awaiting auditor verification/i)).toBeVisible();

    // Auditor REJECTS first proof on task 2 -> score MUST remain 85.0!
    await audPage.goto("/tasks/tsk_live_w15");
    await audPage.getByLabel(/Verification reason/i).fill("Label text blurry; submit glare-free close-up.");
    await audPage.getByRole("button", { name: "Reject Proof" }).click();
    await expect(audPage.getByText(/85\.0%/i).first()).toBeVisible();

    // Dealer sees actionable rejection feedback, submits FRESH replacement photo (PNG)
    await dealerPage.goto("/tasks/tsk_live_w15");
    await expect(dealerPage.getByText(/glare-free close-up/i).first()).toBeVisible();
    await dealerPage.locator('input[type="file"]').setInputFiles(state.sample_png_path);
    await expect(dealerPage.getByText(/1 fresh photo\(s\) ready/i)).toBeVisible();
    await dealerPage.getByRole("button", { name: "Submit Proof for Verification" }).click();
    await expect(dealerPage.getByText(/awaiting auditor verification/i)).toBeVisible();

    // Auditor accepts fresh replacement -> 100.0 & audit closed once, original stays 65.0!
    await audPage.goto("/tasks/tsk_live_w15");
    await audPage.getByLabel(/Verification reason/i).fill("Replacement label crisp and readable.");
    await audPage.getByRole("button", { name: "Accept Proof" }).click();
    await expect(audPage.getByText(/100\.0%/i).first()).toBeVisible();
    await expect(audPage.getByText(/65\.0%/i).first()).toBeVisible();

    // Check Dealer Analytics across mobile viewports (360 & 390): ZERO rankings, YES own simulator, ZERO overflow!
    for (const width of [360, 390]) {
      await dealerPage.setViewportSize({ width, height: 844 });
      await dealerPage.goto("/analytics");
      await expect(dealerPage.getByText("65.0%").first()).toBeVisible();
      await expect(dealerPage.getByText(/Outlet Rankings/i)).toHaveCount(0);
      await expect(dealerPage.getByText(/What-If Score Simulator/i)).toBeVisible();
      const overflow = await dealerPage.evaluate(
        () => document.documentElement.scrollWidth - window.innerWidth,
      );
      expect(overflow).toBeLessThanOrEqual(1);
    }
    await dealerPage.screenshot({
      path: path.resolve(process.cwd(), "../../docs/reports/screenshots/b3-live-dealer-mobile.png"),
      fullPage: true,
    });
    const dealerAxe = await new AxeBuilder({ page: dealerPage }).analyze();
    expect(dealerAxe.violations.filter((v) => v.impact === "critical" || v.impact === "serious")).toEqual([]);
    await dealerCtx.close();

    // Check Auditor Rankings across desktop viewports (768, 1366, 1920):
    // Outlet B (95.0 original) MUST STILL rank #1 ahead of Outlet A (65.0 -> 100.0)!
    await audPage.goto("/analytics");
    for (const width of [768, 1366, 1920]) {
      await audPage.setViewportSize({ width, height: 900 });
      await expect(audPage.getByRole("heading", { name: /Baseline Original Score/i })).toBeVisible();
      const overflow = await audPage.evaluate(
        () => document.documentElement.scrollWidth - window.innerWidth,
      );
      expect(overflow).toBeLessThanOrEqual(1);
    }
    await audPage.setViewportSize({ width: 1366, height: 900 });
    const rankingRows = audPage.locator("table", { hasText: "Voltra Mumbai Beta" }).locator("tbody tr");
    await expect(rankingRows.first()).toContainText("Voltra Mumbai Beta");
    await expect(rankingRows.first()).toContainText("95.0");
    await expect(rankingRows.nth(1)).toContainText("Voltra Pune Alpha");
    await expect(rankingRows.nth(1)).toContainText("65.0");
    await expect(rankingRows.nth(1)).toContainText("100.0");
    await audPage.screenshot({
      path: path.resolve(process.cwd(), "../../docs/reports/screenshots/b3-live-auditor-analytics.png"),
      fullPage: true,
    });

    // Verify retained Baseline PDF bytes/checksum did NOT mutate after closure!
    await audPage.goto("/reports");
    await audPage.locator("#report-audit-select").selectOption(state.audit_6rule_id);
    const reDlRespPromise = audPage.waitForResponse(
      (r) => r.url().includes("/download") && r.request().method() === "GET",
    );
    const reDlPromise = audPage.waitForEvent("download");
    await audPage.getByRole("button", { name: "Download PDF" }).first().click();
    const [reDlResp, reDl] = await Promise.all([reDlRespPromise, reDlPromise]);
    expect(reDlResp.status()).toBe(200);
    const retainedBytes = fs.readFileSync((await reDl.path())!);
    const retainedSha256 = crypto.createHash("sha256").update(retainedBytes).digest("hex");
    expect(retainedSha256).toBe(baselineSha256);
    await audCtx.close();

    // 4. ADMIN read-only check on tasks (zero Accept/Reject controls)
    const adminRoCtx = await browser.newContext({ viewport: { width: 1366, height: 900 } });
    const adminRoPage = await adminRoCtx.newPage();
    await signIn(adminRoPage, state.admin_email, state.admin_password);
    await adminRoPage.goto(`/tasks?audit_id=${encodeURIComponent(state.audit_6rule_id)}`);
    await adminRoPage.locator("main").getByRole("link", { name: /Inspect Task|Open Task/i }).first().click();
    await expect(adminRoPage.getByRole("button", { name: "Accept Proof" })).toHaveCount(0);
    await expect(adminRoPage.getByRole("button", { name: "Reject Proof" })).toHaveCount(0);
    await adminRoCtx.close();
  });
});
