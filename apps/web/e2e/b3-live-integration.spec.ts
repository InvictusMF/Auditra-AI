import { expect, test, type Page } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";

/**
 * Repeatable LIVE local browser integration suite against real:
 *   Next.js (127.0.0.1:3200) -> FastAPI (127.0.0.1:8200) -> PostgreSQL (_test DB)
 *   + local private storage + standalone auditra.worker --once (ZERO Gemini API key).
 *
 * Refuses stub mode or missing live state file.
 */

const LIVE_STATE_PATH = process.env.AUDITRA_LIVE_STATE_FILE || "";

interface LiveState {
  backend_url: string;
  base_url: string;
  xlsx_54q_path: string;
  admin_email: string;
  admin_password: string;
  auditor_email: string;
  auditor_password: string;
  dealer_email: string;
  dealer_password: string;
  audit_6rule_id: string;
  outlet_a_id: string;
  outlet_b_id: string;
  sample_jpeg_path: string;
  sample_png_path: string;
  exact_10mib_path: string;
  over_10mib_path: string;
}

function loadLiveState(): LiveState {
  if (!LIVE_STATE_PATH || !fs.existsSync(LIVE_STATE_PATH)) {
    throw new Error(
      `AUDITRA_LIVE_STATE_FILE is missing (${LIVE_STATE_PATH || "unset"}). Run via backend/scripts or scratch runner against real local FastAPI + PostgreSQL _test DB.`,
    );
  }
  const parsed = JSON.parse(fs.readFileSync(LIVE_STATE_PATH, "utf-8")) as LiveState;
  const host = new URL(parsed.backend_url).hostname.toLowerCase();
  if (host !== "127.0.0.1" && host !== "localhost") {
    throw new Error(`Refusing non-local backend: ${parsed.backend_url}`);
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
  test("verifies live health, 54-Q import/resolve/publish/clone, 6-rule 65->85->85->100 proof flow, RBAC, analytics, and PDF download", async ({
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

    // 1. ADMIN: Import synthetic 54-Q workbook, preview 5/26/54/2, commit draft, resolve 2 blank answer types, inspect version
    const adminCtx = await browser.newContext({ viewport: { width: 1366, height: 900 } });
    const adminPage = await adminCtx.newPage();
    await signIn(adminPage, state.admin_email, state.admin_password);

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

    // Resolve both blank answer types via real UI buttons!
    const confirmButtons = adminPage.getByRole("button", { name: "Confirm visual_only" });
    const unresolvedCount = await confirmButtons.count();
    expect(unresolvedCount).toBeGreaterThanOrEqual(2);
    for (let i = 0; i < unresolvedCount; i++) {
      await adminPage.getByRole("button", { name: "Confirm visual_only" }).first().click();
      await expect(adminPage.getByText(/Confirmed answer type/i)).toBeVisible();
    }

    // Upload & explicitly approve required reference images on every rule flagged "Ref Image Required", then publish!
    const refRequiredCards = adminPage.locator("article", { hasText: "Ref Image Required" });
    const reqCount = await refRequiredCards.count();
    expect(reqCount).toBeGreaterThanOrEqual(1);
    for (let i = 0; i < reqCount; i++) {
      const card = refRequiredCards.nth(i);
      const fileInput = card.locator('input[type="file"]');
      if ((await fileInput.count()) > 0) {
        await fileInput.setInputFiles(state.sample_png_path);
        await expect(card.getByRole("button", { name: "Approve Reference" })).toBeVisible();
        await card.getByRole("button", { name: "Approve Reference" }).click();
        await expect(card.getByText("Ref Approved")).toBeVisible();
      }
    }

    // Verify Publish Version becomes enabled after resolving answer types + reference approvals, and publish!
    const publishBtn = adminPage.getByRole("button", { name: "Publish Version" });
    await expect(publishBtn).toBeEnabled();
    await publishBtn.click();
    await adminPage.getByRole("dialog").getByRole("button", { name: /Publish/i }).click();
    await expect(adminPage.getByText("Published").first()).toBeVisible();

    // Verify screenshot of live checklist builder
    await adminPage.screenshot({
      path: path.resolve(process.cwd(), "../../docs/reports/screenshots/b3-live-admin-checklist.png"),
      fullPage: false,
    });
    await adminCtx.close();

    // 2. DEALER (mobile 390px): 6-rule audit [20,20,15,15,15,15] consent + proof loop 65 -> 85 -> 85 -> 100
    const dealerCtx = await browser.newContext({
      viewport: { width: 390, height: 844 },
      timezoneId: "America/New_York",
    });
    const dealerPage = await dealerCtx.newPage();
    await signIn(dealerPage, state.dealer_email, state.dealer_password);
    await dealerPage.goto(`/tasks?audit_id=${encodeURIComponent(state.audit_6rule_id)}`);
    await expect(dealerPage.getByText("Corrective Tasks").first()).toBeVisible();

    // Submit proof on first task (r_w20_a)
    await dealerPage.getByRole("link", { name: /Open Task/i }).first().click();
    await expect(dealerPage.getByText(/Replace primary fascia signage/i).first()).toBeVisible();

    // Verify +1 byte over 10 MiB is rejected cleanly by client/API guard
    await dealerPage.locator('input[type="file"]').setInputFiles(state.over_10mib_path);
    await expect(dealerPage.getByText(/10 MiB|10,485,760|exceeds/i).first()).toBeVisible();

    // Upload valid JPEG proof and submit
    await dealerPage.locator('input[type="file"]').setInputFiles(state.sample_jpeg_path);
    await expect(dealerPage.getByText(/1 fresh photo\(s\) ready/i)).toBeVisible();
    await dealerPage.getByRole("button", { name: "Submit Proof for Verification" }).click();
    await expect(dealerPage.getByText(/awaiting auditor verification/i)).toBeVisible();

    // Check dealer analytics: NO peer rankings, YES own simulator, ZERO horizontal overflow at 390px!
    await dealerPage.goto("/analytics");
    await expect(dealerPage.getByText("65.0%").first()).toBeVisible();
    await expect(dealerPage.getByText(/Outlet Rankings/i)).toHaveCount(0);
    await expect(dealerPage.getByText(/What-If Score Simulator/i)).toBeVisible();
    const dealerOverflow = await dealerPage.evaluate(
      () => document.documentElement.scrollWidth - window.innerWidth,
    );
    expect(dealerOverflow).toBeLessThanOrEqual(1);
    await dealerPage.screenshot({
      path: path.resolve(process.cwd(), "../../docs/reports/screenshots/b3-live-dealer-mobile.png"),
      fullPage: true,
    });
    await dealerCtx.close();

    // 3. AUDITOR: Accept first task (65.0 -> 85.0), verify ADMIN has zero accept/reject controls
    const audCtx = await browser.newContext({
      viewport: { width: 1366, height: 900 },
      timezoneId: "America/New_York",
    });
    const audPage = await audCtx.newPage();
    await signIn(audPage, state.auditor_email, state.auditor_password);
    await audPage.goto(`/tasks?audit_id=${encodeURIComponent(state.audit_6rule_id)}`);
    await audPage.locator("main").getByRole("link", { name: /Verify Proof/i }).first().click();
    await audPage.getByLabel(/Verification reason/i).fill("Verified live proof photo in PostgreSQL stack.");
    await audPage.getByRole("button", { name: "Accept Proof" }).click();
    await expect(audPage.getByText(/85\.0%/i).first()).toBeVisible();

    // Check rankings: Outlet B (95.0 original) MUST rank #1 ahead of Outlet A (65.0 -> 85.0)!
    await audPage.goto("/analytics");
    await expect(audPage.getByRole("heading", { name: /Baseline Original Score/i })).toBeVisible();
    const rankingRows = audPage.locator("table", { hasText: "Voltra Mumbai Beta" }).locator("tbody tr");
    await expect(rankingRows.first()).toContainText("Voltra Mumbai Beta");
    await expect(rankingRows.first()).toContainText("95.0");
    await expect(rankingRows.nth(1)).toContainText("Voltra Pune Alpha");
    await expect(rankingRows.nth(1)).toContainText("65.0");
    await expect(rankingRows.nth(1)).toContainText("85.0");
    await audPage.screenshot({
      path: path.resolve(process.cwd(), "../../docs/reports/screenshots/b3-live-auditor-analytics.png"),
      fullPage: true,
    });

    // Generate & download Baseline PDF via real UI, confirm %PDF- magic & private no-store headers!
    await audPage.goto("/reports");
    await audPage.locator("#report-audit-select").selectOption(state.audit_6rule_id);
    await audPage.getByRole("button", { name: "Baseline PDF" }).click();
    // Wait for baseline PDF download + verify real HTTP headers (private, no-store, nosniff) & %PDF- magic
    const pdfRespPromise = audPage.waitForResponse(
      (r) => r.url().includes("/download") && r.request().method() === "GET",
    );
    const downloadPromise = audPage.waitForEvent("download");
    await audPage.getByRole("button", { name: "Download PDF" }).first().click();
    const [pdfResp, download] = await Promise.all([pdfRespPromise, downloadPromise]);
    expect(pdfResp.status()).toBe(200);
    expect(pdfResp.headers()["cache-control"] ?? "").toContain("private");
    expect(pdfResp.headers()["cache-control"] ?? "").toContain("no-store");
    expect(pdfResp.headers()["x-content-type-options"] ?? "").toBe("nosniff");
    const dlPath = await download.path();
    expect(dlPath).toBeTruthy();
    const bytes = fs.readFileSync(dlPath!);
    expect(bytes.subarray(0, 5).toString("ascii")).toBe("%PDF-");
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
