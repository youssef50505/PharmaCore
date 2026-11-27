import { defineConfig } from '@playwright/test';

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
  },
  webServer: [
    {
      command: 'python3 -m uvicorn app.main:app --host 127.0.0.1 --port 8000',
      cwd: '../backend',
      port: 8000,
      reuseExistingServer: !process.env.CI,
      timeout: 120_000,
      env: {
        PHARMACORE_DEMO_DATA: process.env.E2E_DEMO_DATA ?? '1',
        DATABASE_URL: process.env.E2E_DATABASE_URL || 'sqlite:////tmp/pharmacore-e2e.db',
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
