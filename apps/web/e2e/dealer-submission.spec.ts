import { expect, test } from "@playwright/test";
import {
  VALID_PNG_BYTES,
  resetStubUpstream,
  signInAs,
} from "./helpers/fixtures";

test.describe("Scenario 3: Dealer Dashboard, Validation, Quality Warnings, Draft Refresh & Submit", () => {
  test.beforeEach(async () => {
    await resetStubUpstream();
  });

  test("Dealer sees only own outlet audits, rejects invalid files, displays non-blocking quality warnings, saves & restores draft across hard refresh, and submits once (202)", async ({
    page,
  }) => {
    await signInAs(page, "dealer@test.auditra.local", "DealerTestPassword!9");
    await expect(page).toHaveURL(/\/dealer$/);

    // Own outlet audits visible; other outlet excluded
    await expect(page.getByText("aud_test_assigned")).toBeVisible();
    await expect(page.getByText("aud_test_other_outlet")).toHaveCount(0);

    await page
      .locator("article", { hasText: "aud_test_assigned" })
      .getByRole("link", { name: "Start Audit" })
      .click();
    await expect(page).toHaveURL(/\/dealer\/audits\/aud_test_assigned$/);

    const rule1Card = page.locator("#rule-rule_counter_unobstructed");
    const rule2Card = page.locator("#rule-rule_promo_standee");

    // 1. Reject WebP client-side before network
    const chooseInput1 = rule1Card.locator('input[type="file"]:not([capture])');
    await chooseInput1.setInputFiles({
      name: "legacy.webp",
      mimeType: "image/webp",
      buffer: Buffer.from("RIFFxxxxWEBP", "utf8"),
    });
    await expect(rule1Card.getByRole("alert")).toContainText(/JPEG|PNG/i);

    // 2. Reject > 10 MiB client-side before network
    await chooseInput1.setInputFiles({
      name: "huge.jpg",
      mimeType: "image/jpeg",
      buffer: Buffer.alloc(10_485_761, 0xff),
    });
    await expect(rule1Card.getByRole("alert")).toContainText(/10 MiB/i);

    // 3. Upload dark_counter.png -> triggers non-blocking too_dark quality warning
    await chooseInput1.setInputFiles({
      name: "dark_counter.png",
      mimeType: "image/png",
      buffer: VALID_PNG_BYTES,
    });
    await expect(
      rule1Card.getByText("Photo quality warning (non-blocking)"),
    ).toBeVisible();
    await expect(
      rule1Card.getByText(/Retake the photograph with better lighting/i),
    ).toBeVisible();

    // 4. Mark rule 2 N/A with explanation
    await rule2Card
      .getByLabel("Request Not Applicable (N/A) for this rule")
      .check();
    await rule2Card
      .getByLabel("Explanation for N/A request (required)")
      .fill("Kiosk store has no standee floor zone.");

    // 5. Explicit Save Draft & hard reload persistence
    await page.getByRole("button", { name: "Save Draft" }).click();
    await expect(page.getByText("Saved to server")).toBeVisible();

    await page.reload();
    await expect(
      page.locator("#rule-rule_counter_unobstructed").getByText("Photo quality warning (non-blocking)"),
    ).toBeVisible();
    await expect(
      page
        .locator("#rule-rule_promo_standee")
        .getByLabel("Explanation for N/A request (required)"),
    ).toHaveValue("Kiosk store has no standee floor zone.");

    // 6. Replace photo cleanly
    await page
      .locator("#rule-rule_counter_unobstructed")
      .locator('label:has-text("Replace photo") input[type="file"]')
      .setInputFiles({
        name: "bright_counter.png",
        mimeType: "image/png",
        buffer: VALID_PNG_BYTES,
      });
    await expect(
      page.locator("#rule-rule_counter_unobstructed").getByText("bright_counter.png"),
    ).toBeVisible();

    // 7. Final submit -> 202 receipt in IST
    await page.getByRole("button", { name: "Submit Audit" }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Confirm & Submit" }).click();

    await expect(
      page.getByText(/Submission v1 received for review/i),
    ).toBeVisible();
    await expect(page.getByText(/IST \(Asia\/Kolkata\)/i).first()).toBeVisible();
  });
});
