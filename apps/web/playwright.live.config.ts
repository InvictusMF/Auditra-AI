import { defineConfig, devices } from "@playwright/test";

const liveBaseUrl = process.env.PW_LIVE_BASE_URL || "http://127.0.0.1:3200";
const liveBackendUrl = process.env.PW_LIVE_BACKEND_URL || "http://127.0.0.1:8200";

function assertLocalUrl(rawUrl: string, label: string): void {
  const parsed = new URL(rawUrl);
  const host = parsed.hostname.toLowerCase();
  if (host !== "127.0.0.1" && host !== "localhost" && host !== "::1") {
    throw new Error(
      `Refusing to run live browser tests against non-local ${label}: ${parsed.origin}`,
    );
  }
}

assertLocalUrl(liveBaseUrl, "PW_LIVE_BASE_URL");
assertLocalUrl(liveBackendUrl, "PW_LIVE_BACKEND_URL");

export default defineConfig({
  testDir: "./e2e",
  testMatch: /b3-live-integration\.spec\.ts/,
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 120_000,
  expect: {
    timeout: 15_000,
  },
  reporter: [["list"]],
  use: {
    baseURL: liveBaseUrl,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    channel: process.env.PW_CHANNEL || "chrome",
  },
  projects: [
    {
      name: "chromium-live",
      use: { ...devices["Desktop Chrome"] },
    },
  ],
  // Expects real local FastAPI + disposable _test PG + standalone worker started by scripts/run-live-e2e.py
  // (never intercepts requests with stubs).
});
