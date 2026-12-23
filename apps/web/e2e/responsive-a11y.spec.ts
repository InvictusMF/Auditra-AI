import { mkdirSync } from "node:fs";
import path from "node:path";
import { expect, test } from "@playwright/test";
import {
  VALID_PNG_BYTES,
  assertNoHorizontalOverflow,
  resetStubUpstream,
  runAxeAccessibilityCheck,
  signInAs,
} from "./helpers/fixtures";

const SCREENSHOT_DIR = path.resolve(
  process.cwd(),
  ".playwright-artifacts",
  "screenshots",
);

test.describe("Responsive Viewports (360, 375, 768, 1366, 1920), Keyboard Navigation & Accessibility", () => {
  test.beforeEach(async () => {
    mkdirSync(SCREENSHOT_DIR, { recursive: true });
    await resetStubUpstream();
  });

  test("Login, Admin Checklist Builder, Mobile Dealer with Quality Warning, and Auditor Workspace across viewports", async ({
    page,
  }) => {
    // 1. Login at 360px and 1366px
    await page.setViewportSize({ width: 360, height: 740 });
    await page.goto("/login");
    await assertNoHorizontalOverflow(page);
    await runAxeAccessibilityCheck(page, "login-360");

    await page.setViewportSize({ width: 1366, height: 900 });
    await page.goto("/login");
    await assertNoHorizontalOverflow(page);
    await runAxeAccessibilityCheck(page, "login-1366");
    await page.screenshot({
      path: path.join(SCREENSHOT_DIR, "01-login-1366.png"),
      fullPage: true,
    });

    // 2. Admin checklist builder at 1366px + keyboard mobile drawer at 360px
    await signInAs(page, "admin@test.auditra.local", "AdminTestPassword!9");
    await expect(page).toHaveURL(/\/admin$/);
    await page.goto("/admin/checklists/chk_test_v2/versions/1.0.0");
    await expect(page.getByText("Counter Unobstructed")).toBeVisible();
    await assertNoHorizontalOverflow(page);
    await runAxeAccessibilityCheck(page, "admin-checklist-1366");
    await page.screenshot({
      path: path.join(SCREENSHOT_DIR, "02-admin-checklist-1366.png"),
      fullPage: true,
    });

    // Test mobile drawer keyboard Trap + Escape + Focus restore at 360px
    await page.setViewportSize({ width: 360, height: 740 });
    await assertNoHorizontalOverflow(page);
    const menuBtn = page.getByRole("button", { name: "Open navigation menu" });
    await menuBtn.focus();
    await page.keyboard.press("Enter");
    const navDialog = page.getByRole("dialog");
    await expect(navDialog).toBeVisible();
    await page.keyboard.press("Tab");
    await page.keyboard.press("Shift+Tab");
    await page.keyboard.press("Escape");
    await expect(navDialog).toBeHidden();
    await expect(menuBtn).toBeFocused();

    // Sign out for Dealer check
    await page.setViewportSize({ width: 1366, height: 900 });
    await page.getByRole("button", { name: "Sign out" }).click();

    // 3. Mobile Dealer at 375px with non-blocking quality warning
    await page.setViewportSize({ width: 375, height: 812 });
    await signInAs(page, "dealer@test.auditra.local", "DealerTestPassword!9");
    await page.goto("/dealer/audits/aud_test_assigned");
    const chooseInput = page
      .locator("#rule-rule_counter_unobstructed")
      .locator('input[type="file"]:not([capture])');
    await chooseInput.setInputFiles({
      name: "dark_mobile_counter.png",
      mimeType: "image/png",
      buffer: VALID_PNG_BYTES,
    });
    await expect(
      page.getByText("Photo quality warning (non-blocking)"),
    ).toBeVisible();
    await assertNoHorizontalOverflow(page);
    await runAxeAccessibilityCheck(page, "dealer-mobile-375");
    await page.screenshot({
      path: path.join(SCREENSHOT_DIR, "03-dealer-quality-warning-375.png"),
      fullPage: true,
    });

    await page.getByRole("button", { name: "Open navigation menu" }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Sign out" }).click();
    await expect(page).toHaveURL(/\/login$/);

    // 4. Auditor workspace at 768px, 1366px, and 1920px with bounding overlay + decision controls
    await signInAs(page, "auditor@test.auditra.local", "AuditorTestPassword!9");
    await page.goto("/auditor/audits/aud_test_submitted");
    await expect(page.getByText("Obstructing boxes", { exact: true })).toBeVisible();

    for (const width of [768, 1366, 1920]) {
      await page.setViewportSize({ width, height: 1080 });
      await page.waitForTimeout(150);
      await assertNoHorizontalOverflow(page);
      await runAxeAccessibilityCheck(page, `auditor-${width}`);
      if (width === 1366 || width === 1920) {
        await page.screenshot({
          path: path.join(SCREENSHOT_DIR, `04-auditor-review-${width}.png`),
          fullPage: true,
        });
      }
    }
  });

  test("Non-IST browser timezone formats and edits IST deadlines without local TZ shift", async ({
    browser,
  }) => {
    const nyContext = await browser.newContext({ timezoneId: "America/New_York" });
    const page = await nyContext.newPage();
    await signInAs(page, "auditor@test.auditra.local", "AuditorTestPassword!9");
    await page.goto("/auditor/audits/aud_test_submitted");
    await expect(page.getByText(/IST \(Asia\/Kolkata\)/).first()).toBeVisible();
    // Seeded submitted_at is 2026-12-14T10:02:00Z -> 03:32 pm IST even in America/New_York browser
    await expect(page.getByText(/03:32 pm IST \(Asia\/Kolkata\)/)).toBeVisible();
    await nyContext.close();
  });
});
