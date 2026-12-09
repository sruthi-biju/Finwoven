import { defineConfig, devices } from "@playwright/test"

// Smoke tests run against demo mode (python scripts/dev.py demo), which must already be up:
// FastAPI serves the built app on the same origin under the strict CSP (ADR-019).
const baseURL = process.env.FINWOVEN_E2E_BASE_URL ?? "http://127.0.0.1:8000"
const executablePath = process.env.FINWOVEN_E2E_CHROMIUM

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: false,
  workers: 1,
  retries: 0,
  forbidOnly: Boolean(process.env.CI),
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: {
    baseURL,
    trace: "off",
    screenshot: "only-on-failure",
  },
  projects: [
    {
      name: "chromium",
      use: { ...devices["Desktop Chrome"], launchOptions: executablePath ? { executablePath } : {} },
    },
  ],
})
