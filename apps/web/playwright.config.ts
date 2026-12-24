import { defineConfig, devices } from "@playwright/test";

const webPort = Number(process.env.PW_WEB_PORT || "3100");
const stubPort = Number(process.env.STUB_UPSTREAM_PORT || "8199");
const baseUrl = process.env.PW_BASE_URL || `http://127.0.0.1:${webPort}`;

export default defineConfig({
  testDir: "./e2e",
  testIgnore: /b3-live-integration\.spec\.ts/,
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 45_000,
  expect: {
    timeout: 10_000,
  },
  reporter: [["list"]],
  use: {
    baseURL: baseUrl,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    channel: process.env.PW_CHANNEL || "chrome",
  },
  projects: [
    {
      name: "chromium-desktop",
      use: { ...devices["Desktop Chrome"] },
    },
  ],
  webServer: process.env.PW_SKIP_WEBSERVER
    ? undefined
    : [
        {
          command: "node tests/stub-upstream.mjs",
          port: stubPort,
          reuseExistingServer: false,
          env: {
            ...process.env,
            STUB_UPSTREAM_PORT: String(stubPort),
          },
        },
        {
          command: `node node_modules/next/dist/bin/next start -H 127.0.0.1 -p ${webPort}`,
          port: webPort,
          reuseExistingServer: false,
          timeout: 60_000,
          env: {
            ...process.env,
            BACKEND_API_BASE_URL: `http://127.0.0.1:${stubPort}`,
            PORT: String(webPort),
          },
        },
      ],
});
