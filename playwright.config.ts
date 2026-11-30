// Screenshot harness: captures key pages at phone, tablet and desktop widths
// against a seeded local database. See "Screenshots" in README.md.
import {defineConfig} from '@playwright/test';

const PORT = Number(process.env.SCREENSHOTS_PORT ?? 6070);
const BASE_URL = `http://127.0.0.1:${PORT}`;

export default defineConfig({
  testDir: './e2e',
  outputDir: './e2e/.results',
  // Pages only read the seeded database, so they can be captured in parallel.
  fullyParallel: true,
  reporter: [['list']],
  timeout: 60_000,
  use: {
    baseURL: BASE_URL,
    colorScheme: 'light',
    locale: 'en-US',
    timezoneId: 'UTC',
    deviceScaleFactor: 1,
    // Playwright's bundled Chromium is used by default (`npx playwright install
    // chromium`). Point this at another Chromium when that one can't run here.
    launchOptions: {executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH || undefined},
  },
  projects: [
    {name: '375', use: {viewport: {width: 375, height: 812}, isMobile: true, hasTouch: true}},
    {name: '768', use: {viewport: {width: 768, height: 1024}, isMobile: true, hasTouch: true}},
    {name: '1280', use: {viewport: {width: 1280, height: 800}}},
  ],
  webServer: {
    command: 'scripts/screenshots/serve.sh',
    url: `${BASE_URL}/api/healthz`,
    env: {SCREENSHOTS_PORT: String(PORT)},
    // Seeding plus a production build takes a minute or two.
    timeout: 300_000,
    reuseExistingServer: !process.env.CI,
    stdout: 'ignore',
    stderr: 'pipe',
  },
});
