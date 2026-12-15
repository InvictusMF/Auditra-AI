import { expect, test } from "@playwright/test";
import {
  resetStubUpstream,
  signInAs,
} from "./helpers/fixtures";

test.describe("Scenarios 1 & 2: Auth, Activation, Admin Outlets, Checklists & Audit Assignment", () => {
  test.beforeEach(async () => {
    await resetStubUpstream();
  });

  test("Scenario 1: Admin provisions dealer & auditor, both activate, refresh restores session, password change rotates, logout & disable block access", async ({
    page,
    browser,
  }) => {
    await page.goto("/status");
    await expect(page.getByText("Reachable", { exact: true })).toBeVisible();
    await expect(page.getByText("Ready", { exact: true })).toBeVisible();

    await signInAs(page, "admin@test.auditra.local", "AdminTestPassword!9");
    await expect(page).toHaveURL(/\/admin$/);
    await expect(
      page.getByRole("heading", { name: "Administrator Overview" }),
    ).toBeVisible();

    // Capture sanitized login & admin screenshots are handled cleanly in responsive spec; here verify workflow end-to-end.
    await page.getByRole("link", { name: "Accounts" }).click();
    await expect(page).toHaveURL(/\/admin\/accounts$/);

    // Provision a new dealer
    await page.getByRole("button", { name: "Provision Account" }).click();
    const provisionDialog = page.getByRole("dialog");
    await provisionDialog
      .getByLabel("Email address")
      .fill("newdealer@test.auditra.local");
    await provisionDialog.getByLabel("Full name").fill("New Test Dealer");
    await provisionDialog.getByLabel("Role").selectOption("DEALER");
    await provisionDialog
      .getByRole("button", { name: "Create & Issue Link" })
      .click();

    const dealerActivationInput = page.getByLabel("One-time activation URL");
    await expect(dealerActivationInput).toBeVisible();
    const dealerActivationUrl = await dealerActivationInput.inputValue();
    await page.getByRole("button", { name: "Dismiss activation link" }).click();
    await expect(dealerActivationInput).toBeHidden();

    // Provision a new auditor
    await page.getByRole("button", { name: "Provision Account" }).click();
    const audDialog = page.getByRole("dialog");
    await audDialog
      .getByLabel("Email address")
      .fill("newauditor@test.auditra.local");
    await audDialog.getByLabel("Full name").fill("New Test Auditor");
    await audDialog.getByLabel("Role").selectOption("AUDITOR");
    await audDialog.getByRole("button", { name: "Create & Issue Link" }).click();

    const auditorActivationUrl = await page
      .getByLabel("One-time activation URL")
      .inputValue();
    await page.getByRole("button", { name: "Dismiss activation link" }).click();

    // Sign out as admin
    await page.getByRole("button", { name: "Sign out" }).click();
    await expect(page).toHaveURL(/\/login$/);

    // Activate new dealer via activation URL
    await page.goto(dealerActivationUrl);
    await expect(page.getByText("New Test Dealer")).toBeVisible();
    await page.getByLabel("New password", { exact: true }).fill("DealerActivated!99");
    await page.getByLabel("Confirm new password").fill("DealerActivated!99");
    await page.getByRole("button", { name: "Activate account" }).click();
    await expect(page).toHaveURL(/\/login\?activated=1/);

    // Sign in as new dealer
    await signInAs(page, "newdealer@test.auditra.local", "DealerActivated!99");
    await expect(page).toHaveURL(/\/dealer$/);

    // Refresh restores session
    await page.reload();
    await expect(page).toHaveURL(/\/dealer$/);
    await expect(page.getByRole("heading", { name: "My Audits" })).toBeVisible();

    // Verify no secrets in localStorage / sessionStorage
    const storageValues = await page.evaluate(() => ({
      local: JSON.stringify(window.localStorage),
      session: JSON.stringify(window.sessionStorage),
    }));
    expect(storageValues.local).toBe("{}");
    expect(storageValues.session).toBe("{}");

    // Change password rotates session
    await page.goto("/settings/security");
    await page.getByLabel("Current password").fill("DealerActivated!99");
    await page.getByLabel("New password", { exact: true }).fill("DealerRotated!88");
    await page.getByLabel("Confirm new password").fill("DealerRotated!88");
    await page.getByRole("button", { name: "Update password" }).click();
    await expect(page.getByText(/Password updated and session rotated/i)).toBeVisible();

    await page.getByRole("button", { name: "Sign out" }).click();
    await expect(page).toHaveURL(/\/login$/);

    // Activate new auditor in an isolated browser context
    const auditorContext = await browser.newContext();
    const auditorPage = await auditorContext.newPage();
    await auditorPage.goto(auditorActivationUrl);
    await auditorPage.getByLabel("New password", { exact: true }).fill("AuditorActivated!99");
    await auditorPage.getByLabel("Confirm new password").fill("AuditorActivated!99");
    await auditorPage.getByRole("button", { name: "Activate account" }).click();
    await expect(auditorPage).toHaveURL(/\/login\?activated=1/);
    await signInAs(auditorPage, "newauditor@test.auditra.local", "AuditorActivated!99");
    await expect(auditorPage).toHaveURL(/\/auditor$/);
    await auditorContext.close();

    // Admin disables new dealer -> disabled dealer cannot sign in
    await signInAs(page, "admin@test.auditra.local", "AdminTestPassword!9");
    await page.goto("/admin/accounts");
    const dealerRow = page.locator("tr", { hasText: "newdealer@test.auditra.local" });
    await dealerRow.getByRole("button", { name: "Disable" }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Disable Account" }).click();
    await expect(dealerRow.getByText("Disabled")).toBeVisible();

    await page.getByRole("button", { name: "Sign out" }).click();
    await expect(page).toHaveURL(/\/login$/);
    await signInAs(page, "newdealer@test.auditra.local", "DealerRotated!88", {
      expectSuccess: false,
    });
    await expect(page.getByRole("alert").filter({ hasText: /disabled/i })).toBeVisible();
  });

  test("Scenario 2: Admin creates outlet, publishes multi-rule checklist with reference image, assigns audit, clones to v1.1.0 without altering existing assignment", async ({
    page,
  }) => {
    await signInAs(page, "admin@test.auditra.local", "AdminTestPassword!9");
    await expect(page).toHaveURL(/\/admin$/);

    // Create new outlet
    await page.getByRole("link", { name: "Outlets", exact: true }).click();
    await page.getByRole("button", { name: "New Outlet" }).click();
    const outletDlg = page.getByRole("dialog");
    await outletDlg.getByLabel("Outlet code").fill("tst-003");
    await outletDlg.getByLabel("Outlet name").fill("Test Outlet Gamma");
    await outletDlg.getByLabel("City").fill("Bengaluru");
    await outletDlg.getByLabel("Assigned dealer (optional)").selectOption("usr_dealer_test");
    await outletDlg.getByRole("button", { name: "Create Outlet" }).click();
    await expect(page.getByText("TST-003")).toBeVisible();

    // Create checklist draft, add rule + reference image, preview, publish, clone
    await page.getByRole("link", { name: "Checklists" }).click();
    await page.getByRole("button", { name: "New Draft Checklist" }).click();
    const chkDlg = page.getByRole("dialog");
    await chkDlg.getByLabel("Checklist ID slug (optional)").fill("chk_gamma_ops");
    await chkDlg.getByLabel("Initial version").fill("1.0.0");
    await chkDlg.getByLabel("Title").fill("Gamma Store Checklist");
    await chkDlg.getByRole("button", { name: "Create Draft" }).click();

    await expect(page).toHaveURL(/\/admin\/checklists\/chk_gamma_ops\/versions\/1\.0\.0$/);

    // Add a rule
    await page.getByRole("button", { name: "Add Rule" }).click();
    const ruleDlg = page.getByRole("dialog");
    await ruleDlg.getByLabel("Rule ID slug").fill("rule_signage_gamma");
    await ruleDlg.getByLabel("Rule title").fill("Signage Visible");
    await ruleDlg.getByLabel("Category").fill("brand_merchandising");
    await ruleDlg.getByLabel("Visible criterion").fill("Primary fascia sign lit and readable.");
    await ruleDlg.getByLabel("Required photographic view").fill("Wide front fascia photo.");
    await ruleDlg.getByLabel("Weight (metadata)").fill("3");
    await ruleDlg.getByLabel("Require private reference image before publishing").check();
    await ruleDlg.getByRole("button", { name: "Add Rule" }).click();

    await expect(page.getByText("Signage Visible")).toBeVisible();

    // Upload private reference image
    const refInput = page.locator('input[type="file"]').first();
    await refInput.setInputFiles({
      name: "ref_signage.png",
      mimeType: "image/png",
      buffer: Buffer.from(
        "iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAIAAAD91JpzAAAADklEQVR4nGP4z8DwHwAFAAH/iZk9HQAAAABJRU5ErkJggg==",
        "base64",
      ),
    });
    await expect(page.getByText(/Reference image attached/i)).toBeVisible();

    // Check Dealer Preview
    await page.getByRole("button", { name: "Dealer Preview" }).click();
    await expect(page.getByText("Dealer View")).toBeVisible();
    await page.getByRole("button", { name: "Back to Builder" }).click();

    // Publish
    await page.getByRole("button", { name: "Publish Version" }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Publish & Lock Version" }).click();
    await expect(page.getByText("Published (Immutable)")).toBeVisible();

    // Assign audit with published v1.0.0
    await page.getByRole("link", { name: "Audits" }).click();
    await page.getByRole("button", { name: "Assign Audit" }).click();
    const assignDlg = page.getByRole("dialog");
    await assignDlg
      .getByLabel("Active outlet", { exact: true })
      .selectOption({ label: "TST-003 — Test Outlet Gamma (Dealer: Test Dealer One)" });
    await assignDlg
      .getByLabel("Published checklist version")
      .selectOption("chk_gamma_ops::1.0.0");
    await assignDlg.getByLabel("Active auditor").selectOption("usr_auditor_test");
    await assignDlg.getByRole("button", { name: "Assign Audit" }).click();

    const assignedRow = page.locator("tr", { hasText: "Test Outlet Gamma" });
    await expect(assignedRow).toBeVisible();
    await assignedRow.getByRole("link", { name: "Oversight" }).click();
    await expect(page.getByText(/chk_gamma_ops v1\.0\.0/i)).toBeVisible();
    await expect(page.getByText("Signage Visible")).toBeVisible();

    // Clone checklist v1.0.0 -> v1.1.0 and add another rule in draft v1.1.0
    await page.goto("/admin/checklists/chk_gamma_ops/versions/1.0.0");
    await page.getByRole("button", { name: "Clone to New Draft" }).click();
    await page.getByRole("dialog").getByLabel("New version number").fill("1.1.0");
    await page.getByRole("dialog").getByRole("button", { name: "Clone Draft" }).click();
    await expect(page).toHaveURL(/\/admin\/checklists\/chk_gamma_ops\/versions\/1\.1\.0$/);
    await page.getByRole("button", { name: "Add Rule" }).click();
    const r2Dlg = page.getByRole("dialog");
    await r2Dlg.getByLabel("Rule ID slug").fill("rule_floor_clean");
    await r2Dlg.getByLabel("Rule title").fill("Floor Clean");
    await r2Dlg.getByLabel("Visible criterion").fill("Floor free of debris.");
    await r2Dlg.getByLabel("Required photographic view").fill("Entryway floor.");
    await r2Dlg.getByRole("button", { name: "Add Rule" }).click();

    // Existing assigned audit still shows only 1 rule from v1.0.0 snapshot
    await page.getByRole("link", { name: "Audits" }).click();
    await page.locator("tr", { hasText: "Test Outlet Gamma" }).getByRole("link", { name: "Oversight" }).click();
    await expect(page.getByText("Frozen Checklist Snapshot (1 rule)")).toBeVisible();
    await expect(page.getByText("Floor Clean")).toHaveCount(0);
  });
});
