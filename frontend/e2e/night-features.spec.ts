import { test, expect } from './fixtures';
import { login, navItem } from './helpers';

/**
 * Regression e2e for features merged on 2026-11-26/27 (lane F):
 *  - rota: add slot, weekly-off sync, grid (owner)
 *  - hours/payroll: scheduled-vs-actual compare + month sales + per-employee bonus
 *  - dashboard: owner KPI panel
 *  - employees: salary history with reason + employment/contract dates (owner)
 * Runs against the seeded demo backend (PHARMACORE_DEMO_DATA=1).
 */
test.describe('night features regression', () => {
  test.describe.configure({ mode: 'serial' });

  test.beforeEach(async ({ page }) => {
    await login(page, 'admin', 'admin123');
  });

  test('rota: owner adds a slot, syncs the weekly off, sees it in the grid', async ({ page }) => {
    await navItem(page, 'Shift Rota').click();
    await expect(page.getByRole('heading', { name: 'Weekly shift rota' })).toBeVisible();

    // the grid only renders once at least one slot exists, so add one first
    await page.getByLabel('Employee', { exact: true }).selectOption({ label: 'Omar Khaled' });
    await page.getByLabel('From', { exact: true }).fill('09:00');
    await page.getByLabel('To', { exact: true }).fill('17:00');
    await page.getByRole('button', { name: 'Add slot' }).click();

    const slot = page.getByTestId('rota-slot').first();
    await expect(slot).toBeVisible();
    await expect(slot).toContainText('09:00');

    // weekly-off sync: the free days of the rota become the weekly off
    await page.getByRole('button', { name: 'Day off = free days' }).first().click();
    await expect(page.getByText(/Weekly off set from the rota|الإجازة الأسبوعية اتحدثت/).first()).toBeVisible();

    // cleanup: delete the slot again so the demo data stays clean (confirm() accepted)
    page.once('dialog', (d) => d.accept());
    await slot.getByRole('button', { name: 'Delete' }).click();
    await expect(page.getByTestId('rota-slot')).toHaveCount(0);
  });

  test('hours: payroll sheet compares schedule to actuals and saves a bonus', async ({ page, request }) => {
    await navItem(page, 'My Hours').click();

    // the compare panel hides when nobody is scheduled: give the cashier a slot today first
    const token = await page.evaluate(() => localStorage.getItem('pharmacore_token'));
    const auth = { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' };
    const users = await (await request.get('/api/users', { headers: auth })).json();
    const cashier = (users as { id: number; username: string }[]).find((u) => u.username === 'cashier')!;
    // weekday in the pharmacy's timezone (the backend clock), not the test machine's: Python Mon=0
    const cairoDay = new Intl.DateTimeFormat('en-US', { weekday: 'short', timeZone: 'Africa/Cairo' }).format(new Date());
    const pyWeekday = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'].indexOf(cairoDay);
    const slot = await (await request.post('/api/rota', { headers: auth, data: { user_id: cashier.id, weekday: pyWeekday, start_time: '09:00', end_time: '17:00' } })).json();

    // reload so the compare panel refetches with the new slot
    await page.reload();
    await expect(page.getByRole('navigation')).toBeVisible({ timeout: 30_000 });
    await navItem(page, 'My Hours').click();

    // scheduled vs actual comparison (rota compare) renders with rows
    await expect(page.getByTestId('rota-compare')).toBeVisible();
    await expect(page.getByTestId('rota-compare-row').first()).toBeVisible();

    // the payroll sheet shows month sales and takes a bonus per employee
    const bonus = page.getByLabel(/Bonus .+/, { exact: false }).first();
    await expect(bonus).toBeVisible();
    await bonus.fill('500');
    await bonus.blur();
    await expect(page.getByLabel(/Bonus .+/).first()).toHaveValue('500', { timeout: 10_000 });
    await expect(page.getByText('Month sales').first()).toBeVisible();
    // reset the bonus so the demo data stays clean
    await page.getByLabel(/Bonus .+/).first().fill('0');
    await page.getByLabel(/Bonus .+/).first().blur();
    // and drop the temporary rota slot
    await request.delete(`/api/rota/${slot.id}`, { headers: auth });
  });

  test('dashboard: owner KPI panel renders', async ({ page }) => {
    await expect(page.getByTestId('owner-kpi')).toBeVisible();
  });

  test('employees: owner records a salary change with reason and contract dates', async ({ page }) => {
    await navItem(page, 'Employees & Shifts').click();

    await page.getByLabel('Employment & contract cashier').click();
    const dialog = page.getByRole('dialog');
    await expect(dialog.getByText('Employment & contract').first()).toBeVisible();

    // contract fields exist and take values
    await dialog.getByLabel('Hire date').fill('2026-01-15');
    await dialog.getByLabel('Contract end date').fill('2027-01-14');

    // salary history: new salary + reason (own Record button, separate from the contract form)
    await dialog.getByPlaceholder('New salary').fill('12000');
    await dialog.getByPlaceholder('Reason').fill('Annual raise');
    await dialog.getByRole('button', { name: /Record|تسجيل/ }).click();

    await expect(page.getByText(/Salary change recorded|تم تسجيل تغيير المرتب/)).toBeVisible({ timeout: 10_000 });
    await expect(dialog.getByText('Annual raise')).toBeVisible();

    // restore the demo salary so later runs see the same data
    await dialog.getByPlaceholder('New salary').fill('6000');
    await dialog.getByPlaceholder('Reason').fill('reset to demo value');
    await dialog.getByRole('button', { name: /Record|تسجيل/ }).click();
    await expect(page.getByText(/reset to demo value/)).toBeVisible({ timeout: 10_000 });

    // save the contract form and check it persists
    await dialog.getByRole('button', { name: /Save|حفظ/ }).last().click();
    await expect(page.getByText(/Employment details saved|تم حفظ بيانات التعيين والعقد/)).toBeVisible({ timeout: 10_000 });
    await page.getByLabel('Employment & contract cashier').click();
    // The contract fields are the product's own date box now, not a native date input: it prints dd/mm/yyyy
    // (Arabic-Indic digits in Arabic) and still stores an ISO day. Assert the day, not the browser's format.
    await expect(page.getByRole('dialog').getByLabel('Contract end date'))
      .toHaveValue(/^(2027-01-14|14\/01\/2027|١٤\/٠١\/٢٠٢٧)$/);
  });
});
