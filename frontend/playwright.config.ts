import { defineConfig } from "@playwright/test";

const PORT = 8123;
// A fresh database each run, and no keys, so nothing real can be called or charged.
const EMPTY = ["LOCAL_MODEL_PATH", "LLM_BASE_URL", "STRIPE_SECRET_KEY", "SENDGRID_API_KEY", "TWILIO_ACCOUNT_SID", "GOOGLE_MAPS_API_KEY", "EBAY_CLIENT_ID"];

export default defineConfig({
  testDir: "e2e",
  timeout: 60_000,
  expect: { timeout: 20_000 },
  fullyParallel: true,
  workers: 3,
  forbidOnly: true,
  reporter: "list",
  use: { baseURL: `http://localhost:${PORT}`, actionTimeout: 20_000, trace: "retain-on-failure" },
  webServer: {
    command: `uv run uvicorn hagglebot.main:app --port ${PORT}`,
    cwd: "../backend",
    url: `http://localhost:${PORT}/api/config`,
    env: {
      ...Object.fromEntries(EMPTY.map((name) => [name, ""])),
      DATABASE_PATH: ":memory:",
      OUTBOX_PATH: "../frontend/test-results/outbox",
      PUBLIC_URL: `http://localhost:${PORT}`,
    },
  },
});
