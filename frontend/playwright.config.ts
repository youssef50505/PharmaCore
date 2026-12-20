import { defineConfig } from '@playwright/test';
import { e2eDatabaseUrl } from './e2e/e2eDatabase';

export default defineConfig({
  testDir: './e2e',
  timeout: 60_000,
  retries: process.env.CI ? 1 : 0,
  workers: 1,
  // CI uploads playwright-report on failure; without the html reporter there is nothing to upload
  // and a failed visual test leaves no expected/actual/diff images behind.
  reporter: process.env.CI ? [['list'], ['html', { open: 'never' }]] : 'list',
  use: {
    baseURL: 'http://localhost:5173',
    headless: true,
    // the backend keeps Africa/Cairo wall time (app.core.clock); the browser must agree or seeded
    // "today" content flips a day between 22:00 and 24:00 UTC and the visual baselines drift
    timezoneId: 'Africa/Cairo',
    // A red run has to be diagnosable from its own artifact: a trace and a video of the first retry show what the
    // page looked like at the failing step, and the failure screenshot is always kept. Without these, working out why
    // an input landed on the wrong value means re-deriving it from the component source (#2681).
    trace: 'on-first-retry',
    video: 'on-first-retry',
    screenshot: 'only-on-failure',
  },
  // Keep the baseline file names as they are (the default template would add the project name
  // and orphan every committed image).
  snapshotPathTemplate: '{testDir}/{testFileDir}/{testFileName}-snapshots/{arg}{-snapshotSuffix}{ext}',
  // Two projects so CI can run the screenshots first, against the demo database before the
  // other specs have sold, refunded and corrected things: the visual baselines are the page as
  // seeded, so running them last compared them against a database no baseline was made from.
  projects: [
    { name: 'visual', testMatch: /visual\.spec\.ts/ },
    { name: 'e2e', testIgnore: /visual\.spec\.ts/ },
  ],
  webServer: [
    {
      command: 'python3 -m uvicorn app.main:app --host 127.0.0.1 --port 8000',
      cwd: '../backend',
      port: 8000,
      reuseExistingServer: !process.env.CI,
      timeout: 120_000,
      env: {
        PHARMACORE_DEMO_DATA: process.env.E2E_DEMO_DATA ?? '1',
        DATABASE_URL: e2eDatabaseUrl(),
      },
    },
    {
      command: 'npm run dev',
      port: 5173,
      reuseExistingServer: !process.env.CI,
      timeout: 120_000,
    },
  ],
});
