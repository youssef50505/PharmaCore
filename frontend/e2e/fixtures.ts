import { test as base, expect } from '@playwright/test';
import type { APIRequestContext } from '@playwright/test';
import { basename } from 'node:path';
import { e2eDatabaseUrl, isDemoDatabase } from './e2eDatabase';

// The whole run shares one API process and one SQLite file (playwright.config.ts starts the server once), so
// without a reset a spec decides what the next one sees. Measured on PR #2332: POS-UI-02 could not put 2 boxes
// in the cart because an earlier spec had sold the last one, and the shared cashier flow got 400 from
// POST /api/shifts/open because an earlier spec left a shift open (#2333).
//
// Every spec file now starts from the demo dataset: before the first test of each file the database is wiped and
// reseeded through the product's own "Restore demo data" (POST /api/admin/reset-demo-data), the same path
// Settings -> Restore demo data uses. Tests inside one file still share their file's database, which specs that
// build a flow across tests need, and a spec file that writes during its first test no longer changes the next
// file's starting point.
//
// Import `test` from here instead of from '@playwright/test'; everything else is re-exported unchanged.

export * from '@playwright/test';

/** A connection string without the password, for a message a developer may paste into an issue. */
function withoutCredentials(url: string): string {
  return url.replace(/\/\/[^@/]*@/, '//***@');
}

/**
 * The reset wipes every table and reseeds. That is only ever right for the throwaway database the suite runs on,
 * so it refuses to run against anything whose name does not say e2e: an E2E_DATABASE_URL pointing at a staging or
 * production pharmacy would otherwise be emptied 47 times in one run.
 */
function assertThisIsTheE2eDatabase() {
  if (process.env.E2E_ALLOW_DEMO_RESET === '1') return;
  const url = e2eDatabaseUrl();
  if (isDemoDatabase(url)) return;
  throw new Error(
    `refusing to reset ${withoutCredentials(url)}: the per-spec reset empties and reseeds the database, and this ` +
      'is not the e2e one. Point E2E_DATABASE_URL at a throwaway file whose name says e2e, or set ' +
      'E2E_ALLOW_DEMO_RESET=1 if you are certain this database is a demo one that may be wiped.',
  );
}

/** Wipe the database and load the demo dataset again. Admin credentials are the demo's own. */
export async function resetDemoDatabase(request: APIRequestContext) {
  assertThisIsTheE2eDatabase();
  const login = await request.post('/api/auth/login', { data: { username: 'admin', password: 'admin123' } });
  expect(login.ok(), `admin login before the demo reset answered ${login.status()}`).toBeTruthy();
  const { access_token } = await login.json();
  const reset = await request.post('/api/admin/reset-demo-data', {
    headers: { Authorization: `Bearer ${access_token}` },
  });
  // A spec that runs on leftovers fails somewhere else, later, with a message that names the wrong cause. Say it
  // here instead: the reset did not happen, so this spec has no clean database to run on.
  if (reset.status() === 403) {
    throw new Error(
      'the demo reset did not happen (403): this API is not running in demo mode, so the spec would run on ' +
        'whatever the previous spec left behind. Start it with PHARMACORE_DEMO_DATA=1 on a throwaway database ' +
        '(playwright.config.ts does that), or stop the API you are reusing on port 8000 and let the config start ' +
        'its own',
    );
  }
  expect(reset.ok(), `the demo reset did not happen: ${reset.status()} ${await reset.text()}`).toBeTruthy();
}

// The file whose seed is currently in the database. Module state, so it lives as long as the worker process:
// with the config's single worker every spec file runs in this process, in file order.
let seededFor: string | null = null;

export const test = base.extend<{ demoSeed: void }>({
  // auto, so a spec file gets the seed without asking for it. Runs before the file's first test and after its
  // beforeAll, which is why a file that needs settings on top of the seed sets them per test (see
  // shared-device.spec.ts): anything a beforeAll wrote would be wiped by this reset.
  demoSeed: [
    async ({ request }, use, testInfo) => {
      if (seededFor !== testInfo.file) {
        await resetDemoDatabase(request);
        seededFor = testInfo.file;
        console.log(`[e2e] demo database restored before ${basename(testInfo.file)}`);
      }
      await use();
    },
    { auto: true },
  ],
});
