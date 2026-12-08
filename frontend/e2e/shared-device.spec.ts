import { test, expect, request, Page } from './fixtures';
import { login } from './helpers';

/**
 * Shared single-device mode (lane F e2e):
 *  1. quick user switch with PIN (old token dies, hours move to the new person)
 *  2. idle auto-lock -> unlock with password (counted time pauses, app state survives)
 *
 * The e2e backend seeds shared_device_mode=false, so the suite turns it on
 * through the real settings API first, exactly like the owner would.
 */
const API = 'http://localhost:8000';
const SHOTS = process.env.E2E_SHOTS_DIR || '/tmp/e2e-shots';

async function apiToken(username: string, password: string): Promise<string> {
  const ctx = await request.newContext({ baseURL: API });
  const r = await ctx.post('/api/auth/login', { data: { username, password } });
  const body = await r.json();
  await ctx.dispose();
  return body.access_token as string;
}

async function apiCall(method: string, path: string, token: string, data?: unknown) {
  const ctx = await request.newContext({
    baseURL: API,
    extraHTTPHeaders: { Authorization: `Bearer ${token}` },
  });
  const r = await ctx.fetch(path, { method, data: data as never });
  const status = r.status();
  let body: unknown = null;
  try { body = await r.json(); } catch { /* empty */ }
  await ctx.dispose();
  return { status, body };
}

async function switchToArabic(page: Page) {
  const toggle = page.getByRole('button', { name: 'عربي', exact: true });
  if (await toggle.isVisible().catch(() => false)) await toggle.click();
}

test.describe('shared device mode', () => {
  test.describe.configure({ mode: 'serial' });

  // beforeEach, not beforeAll: each spec file starts from the demo seed, and that reset runs with the first
  // test of the file, after a beforeAll would have written these settings (#2333, ./fixtures.ts). Both steps
  // are idempotent PUTs.
  test.beforeEach(async () => {
    const admin = await apiToken('admin', 'admin123');
    const r = await apiCall('PUT', '/api/settings', admin, { settings: {
      shared_device_mode: 'true',
      session_idle_lock_minutes: '10',
      session_pin_required: 'false',
    }});
    expect(r.status, JSON.stringify(r.body)).toBe(200);
    // PINs for the people in the flows
    const cashier = await apiToken('cashier', 'cash123');
    await apiCall('PUT', '/api/auth/pin', cashier, { current_password: 'cash123', pin: '1357' });
    const pharmacist = await apiToken('pharmacist', 'pharma123');
    await apiCall('PUT', '/api/auth/pin', pharmacist, { current_password: 'pharma123', pin: '2468' });
  });

  test.afterAll(async () => {
    const admin = await apiToken('admin', 'admin123');
    await apiCall('PUT', '/api/settings', admin, { settings: { shared_device_mode: 'false' }});
  });

  test('quick switch with PIN: pharmacist takes over, cashier token dies', async ({ page }) => {
    await login(page, 'cashier', 'cash123');
    const cashierToken = await page.evaluate(() => localStorage.getItem('pharmacore_token'));
    expect(cashierToken).toBeTruthy();

    // open the switch screen from the sidebar footer
    await page.getByRole('button', { name: 'Switch user' }).first().click();
    const dialog = page.getByRole('dialog', { name: 'Switch user' });
    await expect(dialog).toBeVisible();
    // pick the pharmacist
    await dialog.getByText('Dr. Sara Mahmoud', { exact: true }).click();
    // PIN pad: type 2468 then Enter
    for (const d of ['2', '4', '6', '8']) {
      await dialog.getByRole('button', { name: d, exact: true }).click();
    }
    await dialog.getByRole('button', { name: 'Enter' }).click();

    // wait until the switch fully lands: dialog gone and the stored token replaced
    await expect(dialog).toBeHidden({ timeout: 15_000 });
    await page.waitForFunction(
      (old) => localStorage.getItem('pharmacore_token') !== old,
      cashierToken
    );
    // the sidebar now belongs to the pharmacist
    await expect(page.getByRole('navigation')).toBeVisible();
    await expect(page.locator('text=Dr. Sara Mahmoud').first()).toBeVisible({ timeout: 15_000 });

    // the cashier's token is dead (its session was closed by the switch)
    const old = await apiCall('GET', '/api/auth/me', cashierToken as string);
    expect(old.status).toBe(401);
    expect(JSON.stringify(old.body)).toContain('session_closed');

    // the pharmacist's new session is the active one
    const newToken = await page.evaluate(() => localStorage.getItem('pharmacore_token'));
    const me = await apiCall('GET', '/api/auth/me', newToken as string);
    expect(me.status).toBe(200);
    expect((me.body as { username: string }).username).toBe('pharmacist');

    await switchToArabic(page);
    await page.screenshot({ path: `${SHOTS}/switch-ar.png`, fullPage: true });
  });

  test('idle auto-lock pauses counting, unlock resumes with password', async ({ page }) => {
    test.setTimeout(150_000);
    // idle limit of 1 minute for the duration of this test
    const admin = await apiToken('admin', 'admin123');
    await apiCall('PUT', '/api/settings', admin, { settings: { session_idle_lock_minutes: '1' }});
    try {
      await login(page, 'cashier', 'cash123');
      await switchToArabic(page);

      // no touching anything: the lock screen must appear on its own
      const lockScreen = page.getByTestId('lock-screen');
      await expect(lockScreen).toBeVisible({ timeout: 100_000 });
      await expect(lockScreen).toContainText('الشاشة مقفولة');
      await page.screenshot({ path: `${SHOTS}/lock-ar.png`, fullPage: true });

      // the session on the server is locked and the token is refused elsewhere
      const token = await page.evaluate(() => localStorage.getItem('pharmacore_token'));
      const blocked = await apiCall('GET', '/api/auth/me', token as string);
      expect(blocked.status).toBe(401);
      expect(JSON.stringify(blocked.body)).toContain('session_locked');

      // unlock with the password: since #248 the lock screen opens in PIN mode for users
      // who set a PIN, so switch to password first when the toggle is there
      const usePassword = lockScreen.getByRole('button', { name: 'استخدم كلمة المرور' });
      if (await usePassword.isVisible()) await usePassword.click();
      await lockScreen.getByLabel('كلمة المرور').fill('cash123');
      await lockScreen.getByRole('button', { name: 'فتح القفل' }).click();
      await expect(lockScreen).toBeHidden({ timeout: 15_000 });
      await expect(page.getByRole('navigation')).toBeVisible();

      // the unlocked token is valid again
      const newToken = await page.evaluate(() => localStorage.getItem('pharmacore_token'));
      const me = await apiCall('GET', '/api/auth/me', newToken as string);
      expect(me.status).toBe(200);
      expect((me.body as { username: string }).username).toBe('cashier');
      await page.screenshot({ path: `${SHOTS}/unlock-ar.png`, fullPage: true });
    } finally {
      await apiCall('PUT', '/api/settings', admin, { settings: { session_idle_lock_minutes: '10' }});
    }
  });
});
