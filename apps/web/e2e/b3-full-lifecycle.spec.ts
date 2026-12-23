import { expect, test } from "@playwright/test";
import path from "node:path";
import { mkdirSync } from "node:fs";
import {
  VALID_PNG_BYTES,
  assertNoHorizontalOverflow,
  resetStubUpstream,
  runAxeAccessibilityCheck,
  signInAs,
} from "./helpers/fixtures";

const SCREENSHOT_DIR = path.resolve(
  process.cwd(),
  "..",
  "..",
  "docs",
  "reports",
  "screenshots",
);

function saveShotPath(filename: string): string {
  mkdirSync(SCREENSHOT_DIR, { recursive: true });
  return path.join(SCREENSHOT_DIR, filename);
}

test.describe("Batch 3 Dealership Lifecycle, Corrections, Analytics & A11y", () => {
  test.beforeEach(async () => {
    await resetStubUpstream();
  });

  test("Admin template import preview shows 5 groups, 26 focus areas, 54 questions, 2 blockers & Admin has zero proof controls", async ({
    page,
  }) => {
    await signInAs(page, "admin@test.auditra.local", "AdminTestPassword!9");
    await page.goto("/admin/checklists/import");

    await page.locator("#template-xlsx-input").setInputFiles({
      name: "synthetic-54q.xlsx",
      mimeType: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
      buffer: Buffer.from("PK\x03\x04synthetic-preview-stub"),
    });
    await page.getByRole("button", { name: "Run Dry-Run Preview" }).click();

    await expect(page.getByText("5", { exact: true }).first()).toBeVisible();
    await expect(page.getByText("26", { exact: true }).first()).toBeVisible();
    await expect(page.getByText("54", { exact: true }).first()).toBeVisible();
    await expect(page.getByText("1.10").first()).toBeVisible();
    await expect(page.getByText(/Needs Confirmation/i).first()).toBeVisible();

    await assertNoHorizontalOverflow(page);
    await runAxeAccessibilityCheck(page, "admin-checklist-import");
    await page.screenshot({
      path: saveShotPath("b3-admin-import-desktop.png"),
      fullPage: true,
    });

    // Admin must NOT see proof Accept/Reject buttons on corrective tasks
    await page.goto("/tasks/task_sign");
    await expect(page.getByText(/Read-only Admin oversight/i)).toBeVisible();
    await expect(page.getByRole("button", { name: "Accept Proof" })).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Reject Proof" })).toHaveCount(0);
  });

  test("Dealer v3 guided capture wizard consent flow and mobile layout (360/390 px)", async ({
    page,
  }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await signInAs(page, "dealer@test.auditra.local", "DealerTestPassword!9");
    await page.goto("/dealer/audits/aud_b3_wizard");

    await expect(page.getByText(/External Processing Preference:/i)).toBeVisible();
    await page.getByRole("button", { name: "Grant Consent" }).click();
    await expect(page.getByText(/External processing consent recorded/i)).toBeVisible();

    await page.getByRole("button", { name: "Withdraw (Manual Only)" }).click();
    await expect(page.getByText(/manual human auditor review/i)).toBeVisible();

    await assertNoHorizontalOverflow(page);
    await runAxeAccessibilityCheck(page, "dealer-v3-wizard-390");
    await page.screenshot({
      path: saveShotPath("b3-dealer-wizard-mobile-390.png"),
      fullPage: true,
    });

    // Verify 360px phone layout too
    await page.setViewportSize({ width: 360, height: 780 });
    await assertNoHorizontalOverflow(page);
  });

  test("Corrective action loop: 65.0 -> 85.0 (accept) -> 85.0 (reject) -> 100.0 (closed) + notifications + reports", async ({
    page,
  }) => {
    // Dealer opens task_sign, starts, uploads fresh proof, submits
    await signInAs(page, "dealer@test.auditra.local", "DealerTestPassword!9");
    await page.goto("/tasks/task_sign");
    await page.getByRole("button", { name: "Mark In Progress" }).click();
    await expect(page.getByText(/Task started/i)).toBeVisible();

    await page.locator('input[type="file"]').setInputFiles({
      name: "sign-fixed.png",
      mimeType: "image/png",
      buffer: VALID_PNG_BYTES,
    });
    await expect(page.getByText(/1 fresh photo\(s\) ready/i)).toBeVisible();
    await page.getByRole("button", { name: "Submit Proof for Verification" }).click();
    await expect(page.getByText(/awaiting auditor verification/i)).toBeVisible();

    // Dealer also submits proof for task_labels (will be rejected once then replaced)
    await page.goto("/tasks/task_labels");
    await page.locator('input[type="file"]').setInputFiles({
      name: "labels-blurry.png",
      mimeType: "image/png",
      buffer: VALID_PNG_BYTES,
    });
    await expect(page.getByText(/1 fresh photo\(s\) ready/i)).toBeVisible();
    await page.getByRole("button", { name: "Submit Proof for Verification" }).click();
    await expect(page.getByText(/awaiting auditor verification/i)).toBeVisible();

    // Dealer alerts inbox & mark read
    await page.goto("/notifications");
    await expect(page.getByText(/Audit Baseline Approved/i)).toBeVisible();
    await page.getByRole("button", { name: "Mark Read" }).first().click();

    // Dealer analytics must NOT expose peer rankings, while allowing own post-baseline read-only simulator
    await page.goto("/analytics");
    await expect(page.getByText("65.0%").first()).toBeVisible();
    await expect(page.getByText(/Outlet Rankings/i)).toHaveCount(0);
    await expect(page.getByText(/What-If Score Simulator/i)).toBeVisible();
    await page.screenshot({
      path: saveShotPath("b3-dealer-analytics-desktop.png"),
      fullPage: true,
    });

    // Switch to Auditor
    await page.goto("/settings/security");
    await page.getByRole("button", { name: /Sign out/i }).first().click();
    await signInAs(page, "auditor@test.auditra.local", "AuditorTestPassword!9");

    // Auditor accepts task_sign -> 85.0%
    await page.goto("/tasks/task_sign");
    await page.getByLabel(/Verification reason/i).fill("Replacement sign is clean and legible.");
    await page.getByRole("button", { name: "Accept Proof" }).click();
    await expect(page.getByText(/Current Score: 85\.0%/i).first()).toBeVisible();
    await page.screenshot({
      path: saveShotPath("b3-auditor-task-verify-desktop.png"),
      fullPage: true,
    });

    // Auditor rejects task_labels -> stays 85.0%
    await page.goto("/tasks/task_labels");
    await page.getByLabel(/Verification reason/i).fill("Photo glare prevents reading price labels.");
    await page.getByRole("button", { name: "Reject Proof" }).click();
    await expect(page.getByText(/Current score remains unchanged/i).first()).toBeVisible();

    // Analytics & read-only what-if simulator (Auditor)
    await page.goto("/analytics");
    await expect(page.getByText(/Outlet Rankings/i)).toBeVisible();
    await expect(page.getByText("85.0%").first()).toBeVisible();
    await runAxeAccessibilityCheck(page, "auditor-analytics-1366");
    await page.screenshot({
      path: saveShotPath("b3-auditor-analytics-desktop.png"),
      fullPage: true,
    });

    // Test what-if simulator selecting task_labels -> 100.0%
    await page.getByLabel(/r_labels/i).check();
    await page.getByRole("button", { name: "Simulate Selected Fixes" }).click();
    await expect(page.getByText("100.0%").first()).toBeVisible();

    // Switch back to Dealer to resubmit task_labels
    await page.getByRole("button", { name: /Sign out/i }).first().click();
    await signInAs(page, "dealer@test.auditra.local", "DealerTestPassword!9");
    await page.goto("/tasks/task_labels");
    await expect(page.getByText(/Photo glare prevents reading/i).first()).toBeVisible();
    await page.locator('input[type="file"]').setInputFiles({
      name: "labels-clear.png",
      mimeType: "image/png",
      buffer: VALID_PNG_BYTES,
    });
    await expect(page.getByText(/1 fresh photo\(s\) ready/i)).toBeVisible();
    await page.getByRole("button", { name: "Submit Proof for Verification" }).click();
    await expect(page.getByText(/awaiting auditor verification/i)).toBeVisible();

    // Auditor accepts replacement -> 100.0% & closed
    await page.getByRole("button", { name: /Sign out/i }).first().click();
    await signInAs(page, "auditor@test.auditra.local", "AuditorTestPassword!9");
    await page.goto("/tasks/task_labels");
    await page.getByLabel(/Verification reason/i).fill("Updated labels clearly legible.");
    await page.getByRole("button", { name: "Accept Proof" }).click();
    await expect(page.getByText(/Current Score: 100\.0%/i).first()).toBeVisible();
    await expect(page.getByText(/Audit Status: closed/i).first()).toBeVisible();

    // Reports workspace generates Final PDF snapshot
    await page.goto("/reports");
    await page.locator("#report-audit-select").selectOption("aud_b3_demo");
    await page.getByRole("button", { name: "Final PDF" }).click();
    await expect(page.getByRole("button", { name: "Download PDF" }).first()).toBeVisible();

    // Responsive check at 768 & 1920 px
    for (const vp of [
      { width: 768, height: 1024 },
      { width: 1920, height: 1080 },
    ]) {
      await page.setViewportSize(vp);
      await page.goto("/analytics");
      await assertNoHorizontalOverflow(page);
    }
  });
});
