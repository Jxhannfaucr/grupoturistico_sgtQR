import { defineConfig, devices } from "@playwright/test"

export default defineConfig({
  testDir: "./tests/availability",
  fullyParallel: false,
  workers: 1,
  timeout: 45000,
  use: { baseURL: "http://localhost:3000", trace: "off" },
  // Usa el servidor local ya iniciado. Todas las APIs se interceptan en las pruebas.
  projects: [
    { name: "chromium-desktop", use: { ...devices["Desktop Chrome"] } },
    { name: "chromium-mobile", use: { ...devices["Pixel 7"] } },
    { name: "webkit-iphone", use: { ...devices["iPhone 13"], defaultBrowserType: "webkit" } },
  ],
})
