import { defineConfig, devices } from "@playwright/test"
export default defineConfig({
  testDir: "./tests/release", workers: 1, fullyParallel: false, timeout: 60000,
  use: { baseURL: "http://127.0.0.1:3010", trace: "off", screenshot: "off", video: "off" },
  projects: [
    { name: "integrado-chromium", use: { ...devices["Desktop Chrome"] } },
    { name: "integrado-android", use: { ...devices["Pixel 7"] } },
    { name: "integrado-iphone", use: { ...devices["iPhone 13"], defaultBrowserType: "webkit" } },
  ],
})
