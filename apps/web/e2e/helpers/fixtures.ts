import { expect, type Page } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

export const STUB_BASE_URL = `http://127.0.0.1:${process.env.STUB_UPSTREAM_PORT || "8199"}`;

export const VALID_PNG_BYTES = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAIAAAD91JpzAAAAEklEQVR4nGOUqDjBwMDAxAAGAA+aAVzKNULJAAAAAElFTkSuQmCC",
  "base64",
);

export async function resetStubUpstream(): Promise<void> {
  const res = await fetch(`${STUB_BASE_URL}/__test/reset`, { method: "POST" });
  expect(res.ok).toBe(true);
}

export async function configureStubDelay(
  findingDelayMsByRule: Record<string, number>,
): Promise<void> {
  const res = await fetch(`${STUB_BASE_URL}/__test/config`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ findingDelayMsByRule }),
  });
  expect(res.ok).toBe(true);
}

export async function signInAs(
  page: Page,
  email: string,
  password: string,
  options: { expectSuccess?: boolean } = {},
): Promise<void> {
  const { expectSuccess = true } = options;
  await page.goto("/login");
  await page.getByLabel("Email address").fill(email);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  if (expectSuccess) {
    await expect(page).not.toHaveURL(/\/login(?:\?|$)/);
  }
}

export async function assertNoHorizontalOverflow(page: Page): Promise<void> {
  const overflow = await page.evaluate(() => {
    return (
      document.documentElement.scrollWidth >
      document.documentElement.clientWidth
    );
  });
  expect(overflow).toBe(false);
}

export async function runAxeAccessibilityCheck(
  page: Page,
  contextName: string,
): Promise<void> {
  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();

  const seriousOrCritical = results.violations.filter(
    (v) => v.impact === "critical" || v.impact === "serious",
  );
  expect(
    seriousOrCritical,
    `Accessibility violations on ${contextName}: ${JSON.stringify(
      seriousOrCritical.map((v) => ({
        id: v.id,
        impact: v.impact,
        help: v.help,
        nodes: v.nodes.length,
      })),
    )}`,
  ).toEqual([]);
}
