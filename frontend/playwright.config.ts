import { defineConfig } from "@playwright/test";
import { existsSync } from "node:fs";
const chrome = "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe";
export default defineConfig({
  testDir: "./e2e",
  workers: 1,
  retries: 0,
  timeout: 90000,
  expect: { timeout: 12000 },
  use: {
    baseURL: "http://127.0.0.1:8176",
    viewport: { width: 1536, height: 864 },
    launchOptions: existsSync(chrome) ? { executablePath: chrome } : {},
  },
  webServer: {
    command:
      process.platform === "win32"
        ? "..\\.venv\\Scripts\\python.exe ..\\tests\\browser_server.py"
        : "../.venv/bin/python ../tests/browser_server.py",
    url: "http://127.0.0.1:8176/api/health",
    timeout: 60000,
    reuseExistingServer: false,
  },
});
