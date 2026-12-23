import { expect, test } from "@playwright/test";
import {
  VALID_PNG_BYTES,
  configureStubDelay,
  resetStubUpstream,
  signInAs,
} from "./helpers/fixtures";

test.describe("Scenarios 4-9: Auditor Review, Overlays, Race Guards, Provider Failure, Retakes & AuthZ", () => {
  test.beforeEach(async () => {
    await resetStubUpstream();
  });

  test("Scenarios 4, 5 & 8: Validated bounding overlays, race-condition guard on rapid rule switch, override + manual decision under provider_unavailable, and dealer post-completion visibility", async ({
    page,
  }) => {
    // Configure artificial delay on rule_counter_unobstructed finding to prove rapid switch ignores stale response
    await configureStubDelay({ rule_counter_unobstructed: 600 });

    await signInAs(page, "auditor@test.auditra.local", "AuditorTestPassword!9");
    await expect(page).toHaveURL(/\/auditor$/);

    await page
      .locator("article", { hasText: "aud_test_submitted" })
      .getByRole("link", { name: "Open Review" })
      .click();
    await expect(page).toHaveURL(/\/auditor\/audits\/aud_test_submitted$/);

    // Valid region renders, invalid inverted region is suppressed
    const overlayLayer = page.getByLabel("Validated bounding region overlays");
    await expect(overlayLayer.getByText("Obstructing boxes")).toBeVisible();
    await expect(page.getByText("Invalid inverted box")).toHaveCount(0);

    // Toggle overlay Off and On (text alternative remains accessible)
    await page.getByRole("button", { name: /Overlay labels:/ }).click();
    await expect(overlayLayer).toHaveCount(0);
    await page.getByRole("button", { name: /Overlay labels:/ }).click();
    await expect(overlayLayer.getByText("Obstructing boxes")).toBeVisible();

    // Trigger check finding on rule 1 (delayed), immediately switch to rule 2 -> rule 2 stays provider_unavailable
    await page.getByRole("button", { name: "Check finding" }).click();
    await page
      .getByRole("button", { name: /2\. Promotional Standee Present/ })
      .click();
    await page.waitForTimeout(800);
    await expect(
      page.getByText("Vision provider unavailable during scheduled analysis."),
    ).toBeVisible();
    await expect(page.getByText("Boxes obstruct the front counter path.")).toHaveCount(0);

    // Scenario 8: Under provider_unavailable, auditor still sees photo and records manual Pass
    await page.getByRole("button", { name: "Pass", exact: true }).click();
    await page.getByRole("button", { name: "Save Manual Decision" }).click();
    await expect(page.getByText(/Decision recorded for Promotional Standee Present/i)).toBeVisible();

    // Switch back to rule 1 and override AI fail -> pass with mandatory reason
    await page
      .getByRole("button", { name: /1\. Counter Unobstructed/ })
      .click();
    await page
      .getByLabel(/Override to PASS/i)
      .fill("Approach path actually meets 1.2m clearance around side aisle.");
    await page.getByRole("button", { name: /Override AI → PASS/i }).click();
    await expect(page.getByText(/Decision recorded for Counter Unobstructed/i)).toBeVisible();

    // Complete Review
    await page.getByRole("button", { name: "Complete Review" }).click();
    await page
      .getByRole("dialog")
      .getByRole("button", { name: "Complete Review" })
      .click();
    await expect(page.getByText("Audit review completed.")).toBeVisible();

    // Dealer now sees approved human outcomes after review_completed
    await page.getByRole("button", { name: "Sign out" }).click();
    await signInAs(page, "dealer@test.auditra.local", "DealerTestPassword!9");
    await page.goto("/dealer/audits/aud_test_submitted");
    await expect(
      page.getByRole("heading", { name: "Approved Human Audit Results" }),
    ).toBeVisible();
    await expect(
      page.getByText(/Approach path actually meets 1\.2m clearance/i),
    ).toBeVisible();
  });

  test("Scenario 6: Retake request preserves historical v1, dealer submits replacement v2, auditor decides & completes", async ({
    page,
  }) => {
    await signInAs(page, "auditor@test.auditra.local", "AuditorTestPassword!9");
    await page.goto("/auditor/audits/aud_test_submitted");

    // Request retake on rule 1
    await page
      .getByLabel("Retake reason")
      .fill("Boxes block counter; clear boxes and retake wide photo.");
    await page.getByRole("button", { name: "Request Retake" }).click();
    await expect(page.getByText(/Retake requested for rule_counter_unobstructed/i)).toBeVisible();

    // Dealer logs in, sees retake banner, uploads replacement on rule 1, submits retake
    await page.getByRole("button", { name: "Sign out" }).click();
    await expect(page).toHaveURL(/\/login$/);
    await signInAs(page, "dealer@test.auditra.local", "DealerTestPassword!9");
    await page.goto("/dealer/audits/aud_test_submitted");

    await expect(page.getByText(/Retake requested for 1 rule/i)).toBeVisible();
    const rule1 = page.locator("#rule-rule_counter_unobstructed");
    await rule1
      .locator('label:has-text("Replace photo") input[type="file"]')
      .setInputFiles({
        name: "retake_clear.png",
        mimeType: "image/png",
        buffer: VALID_PNG_BYTES,
      });
    await expect(rule1.getByText("retake_clear.png")).toBeVisible();

    await page.getByRole("button", { name: "Submit Retake Evidence" }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Confirm & Submit" }).click();
    await expect(page.getByText(/Submission v2 received for review/i)).toBeVisible();

    // Auditor logs in, verifies historical v1 exists alongside current v2, confirms v2, decides rule 2, completes
    await page.getByRole("button", { name: "Sign out" }).click();
    await expect(page).toHaveURL(/\/login$/);
    await signInAs(page, "auditor@test.auditra.local", "AuditorTestPassword!9");
    await page.goto("/auditor/audits/aud_test_submitted");

    await expect(page.getByRole("button", { name: /Historical Versions \(1\)/ })).toBeVisible();
    await page.getByRole("button", { name: /Confirm AI Proposal \(PASS\)/ }).click();
    await page.getByRole("button", { name: /2\. Promotional Standee Present/ }).click();
    await page.getByRole("button", { name: /Confirm AI Proposal \(PASS\)/ }).click();

    await page.getByRole("button", { name: "Complete Review" }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Complete Review" }).click();
    await expect(page.getByText("Audit review completed.")).toBeVisible();
  });

  test("Scenario 7: Cross-outlet authorization, Admin read-only oversight, and reassigned auditor revocation", async ({
    page,
    browser,
  }) => {
    // Dealer A cannot access Dealer B's audit
    await signInAs(page, "dealer@test.auditra.local", "DealerTestPassword!9");
    await page.goto("/dealer/audits/aud_test_other_outlet");
    await expect(
      page.getByRole("alert").filter({ hasText: /not permitted|403/i }),
    ).toBeVisible();

    // Dealer cannot visit /admin or /auditor
    await page.goto("/admin");
    await expect(page).toHaveURL(/\/unauthorized$/);

    await page.getByRole("button", { name: "Sign out" }).click();
    await expect(page).toHaveURL(/\/login$/);

    // Admin sees read-only oversight on aud_test_submitted (no Confirm/Override/Retake buttons)
    await signInAs(page, "admin@test.auditra.local", "AdminTestPassword!9");
    await page.goto("/admin/audits/aud_test_submitted");
    await expect(page.getByText("Admin Read-Only Oversight")).toBeVisible();
    await expect(page.getByRole("button", { name: /Confirm AI/i })).toHaveCount(0);
    await expect(page.getByRole("button", { name: /Complete Review/i })).toHaveCount(0);

    // Auditor opens aud_test_submitted in an isolated browser context while Admin reassigns it to Auditor Two
    const auditorContext = await browser.newContext();
    const auditorPage = await auditorContext.newPage();
    await signInAs(auditorPage, "auditor@test.auditra.local", "AuditorTestPassword!9");
    await auditorPage.goto("/auditor/audits/aud_test_submitted");
    await expect(auditorPage.getByText("Obstructing boxes")).toBeVisible();

    await page.getByRole("button", { name: "Reassign Auditor" }).click();
    const dlg = page.getByRole("dialog");
    await dlg.getByLabel("New auditor").selectOption("usr_auditor_backup");
    await dlg.getByLabel("Reason").fill("Shift handover to Auditor Two.");
    await dlg.getByRole("button", { name: "Reassign Auditor" }).click();
    await expect(page.getByText("Auditor reassigned.")).toBeVisible();

    // Prior auditor loses access immediately on refresh/action
    await auditorPage.getByRole("button", { name: "Refresh review" }).click();
    await expect(auditorPage.getByText("Audit access unavailable")).toBeVisible();
    await auditorContext.close();
  });

  test("Scenario 5 (N/A paths): Rejecting N/A stays non-terminal until retake/decision; accepting N/A resolves as not_applicable", async ({
    page,
  }) => {
    // 1. Dealer submits aud_test_assigned with N/A explanation on rule_promo_standee
    await signInAs(page, "dealer@test.auditra.local", "DealerTestPassword!9");
    await page.goto("/dealer/audits/aud_test_assigned");
    const rule1 = page.locator("#rule-rule_counter_unobstructed");
    await rule1.locator('input[type="file"]:not([capture])').setInputFiles({
      name: "counter_ok.png",
      mimeType: "image/png",
      buffer: VALID_PNG_BYTES,
    });
    await expect(rule1.getByText("counter_ok.png")).toBeVisible();

    const rule2 = page.locator("#rule-rule_promo_standee");
    await rule2.getByLabel(/Request Not Applicable \(N\/A\)/i).check();
    await rule2
      .getByLabel(/Explanation for N\/A request/i)
      .fill("Kiosk has no physical floor bay for a free-standing standee.");
    await page.getByRole("button", { name: "Submit Audit" }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Confirm & Submit" }).click();
    await expect(page.getByText(/Submission v1 received for review/i)).toBeVisible();

    await page.getByRole("button", { name: "Sign out" }).click();
    await expect(page).toHaveURL(/\/login$/);

    // 2. Auditor rejects N/A -> non-terminal, Complete Review stays disabled, then requests retake
    await signInAs(page, "auditor@test.auditra.local", "AuditorTestPassword!9");
    await page.goto("/auditor/audits/aud_test_assigned");
    await page.getByRole("button", { name: /Confirm AI Proposal \(PASS\)/ }).click();
    await expect(
      page.getByText(/Decision recorded for Counter Unobstructed/i),
    ).toBeVisible();
    await page.getByRole("button", { name: /2\. Promotional Standee Present/ }).click();
    await page
      .getByLabel(/Decision reason \(required to accept or reject N\/A\)/i)
      .fill("Bay space is present next to entrance glass.");
    await page.getByRole("button", { name: "Reject N/A" }).click();
    await expect(
      page.getByText(/Decision recorded for Promotional Standee Present/i),
    ).toBeVisible();
    await expect(page.getByRole("button", { name: "Complete Review" })).toBeDisabled();

    // Request retake on rule 2
    await page
      .getByLabel("Retake reason")
      .fill("Standee required in entrance vestibule.");
    await page.getByRole("button", { name: "Request Retake" }).click();
    await expect(page.getByText(/Retake requested for rule_promo_standee/i)).toBeVisible();

    // 3. Dealer re-submits an updated N/A explanation for the retake -> Auditor accepts N/A & completes
    await page.getByRole("button", { name: "Sign out" }).click();
    await expect(page).toHaveURL(/\/login$/);
    await signInAs(page, "dealer@test.auditra.local", "DealerTestPassword!9");
    await page.goto("/dealer/audits/aud_test_assigned");
    const r2Retake = page.locator("#rule-rule_promo_standee");
    await r2Retake
      .getByLabel(/Explanation for N\/A request/i)
      .fill("Confirmed with regional manager: kiosk bay decommissioned per circular #42.");
    await page.getByRole("button", { name: "Submit Retake Evidence" }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Confirm & Submit" }).click();
    await expect(page.getByText(/Submission v2 received for review/i)).toBeVisible();

    await page.getByRole("button", { name: "Sign out" }).click();
    await expect(page).toHaveURL(/\/login$/);
    await signInAs(page, "auditor@test.auditra.local", "AuditorTestPassword!9");
    await page.goto("/auditor/audits/aud_test_assigned");
    await page.getByRole("button", { name: /2\. Promotional Standee Present/ }).click();
    await page
      .getByLabel(/Decision reason \(required to accept or reject N\/A\)/i)
      .fill("Circular #42 verified; exempting rule 2.");
    await page.getByRole("button", { name: "Accept N/A" }).click();
    await expect(page.getByRole("button", { name: "Complete Review" })).toBeEnabled();
    await page.getByRole("button", { name: "Complete Review" }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Complete Review" }).click();
    await expect(page.getByText("Audit review completed.")).toBeVisible();
  });
});
