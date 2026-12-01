import { defineConfig } from "@playwright/test";

const url = process.env.WAW_E2E_URL || "http://127.0.0.1:8813";

// The in-app real-agent run (tests/acceptance/in_app.spec.ts): the e2e server with the real `opencode` agent (its
// configured model) instead of the fake one. Slow (each agent turn takes minutes) and not part of the e2e suite:
//   cd frontend; npm run build; npx playwright test -c playwright.in-app.config.ts
export default defineConfig({
  testDir: "../tests/acceptance",
  testMatch: /in_app\.spec\.ts/,
  timeout: 4 * 60 * 60_000,
  workers: 1,
  retries: 0,
  reporter: [["list"]],
  use: { baseURL: url, trace: "retain-on-failure", actionTimeout: 60_000, screenshot: "only-on-failure", viewport: { width: 1600, height: 1000 } },
  webServer: {
    command: "../.venv/bin/python ../tests/frontend/start_server.py",
    url: url + "/api/v1/health",
    env: { ...process.env, WAW_E2E_PORT: new URL(url).port || "80", WAW_REAL_AGENT: "1" } as Record<string, string>,
    reuseExistingServer: false,
    timeout: 60_000,
    stdout: "pipe",
    stderr: "pipe",
    gracefulShutdown: { signal: "SIGTERM", timeout: 10_000 },
  },
});
