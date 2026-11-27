// Loopback-only Vite server. Browser tests intercept HTTP at the browser boundary.
import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "./tests",
  testMatch: "**/*.spec.js",
  use: {
    baseURL: "http://127.0.0.1:4195",
    channel: process.env.PLAYWRIGHT_CHANNEL,
  },
  webServer: {
    command: "npm run dev -- --host 127.0.0.1 --port 4195 --strictPort",
    url: "http://127.0.0.1:4195",
  },
});
