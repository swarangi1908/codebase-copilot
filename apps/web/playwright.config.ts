import { defineConfig } from "@playwright/test";

// Runs against the Docker Compose stack, after infra/smoke.sh has indexed a repo.
export default defineConfig({
  testDir: "e2e",
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  use: {
    baseURL: process.env.E2E_URL ?? "http://localhost:8080",
    channel: process.env.E2E_CHANNEL, // "chrome" uses an installed Chrome instead of a download
    trace: "retain-on-failure",
  },
});
