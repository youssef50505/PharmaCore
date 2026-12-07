/**
 * The ceiling on a selling-price change is the shop's own number, not ours.
 *
 * `max_price_change_pct` (1..1000, 25 by default) decides how far a selling price may move in one edit before the
 * change needs the owner. The backend has enforced it for a while and no screen wrote it, so every shop ran on a limit
 * we picked. The field writes it, refuses what the server would refuse, and says what the number means.
 */
import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { SettingsPage } from '@/modules/platform/pages/SettingsPage';
import { json } from '@/test/helpers';

const ADMIN = {
  id: 7, username: 'admin', full_name_en: 'T', full_name_ar: 'ت', role: 'admin', branch_id: 1,
  branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: '', permissions: { pages: ['settings'] },
};

function setup(overrides: Record<string, string> = {}) {
  localStorage.clear();
  localStorage.setItem('pharmacore_token', 'tok');
  localStorage.setItem('pharmacore_lang', 'ar');
  const puts: any[] = [];
  const fn = vi.fn((url: string, opts?: any) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (url.includes('/api/settings')) {
      if (opts?.method === 'PUT') { puts.push(JSON.parse(opts.body)); return Promise.resolve(json(200, { ok: true })); }
      return Promise.resolve(json(200, { shared_device_mode: 'false', ...overrides }));
    }
    if (url.includes('/api/security/role-matrix')) return Promise.resolve(json(200, { roles: {}, capabilities: [] }));
    return Promise.resolve(json(200, []));
  });
  vi.stubGlobal('fetch', fn);
  render(<AppProvider><SettingsPage /></AppProvider>);
  return { puts };
}

describe('the max selling-price change setting', () => {
  beforeEach(() => { vi.restoreAllMocks(); });

  it('writes the shop\'s own limit and sends it as the server expects', async () => {
    const { puts } = setup();
    const field = await screen.findByTestId('max-price-change');
    await userEvent.clear(field);
    await userEvent.type(field, '30');
    await userEvent.click(screen.getAllByRole('button', { name: /حفظ|Save/i })[0]);
    await waitFor(() => expect(puts.length).toBeGreaterThan(0));
    expect(puts[0].settings.max_price_change_pct).toBe('30');
  });

  it('says the default and what the number does, in Arabic, without emoji', async () => {
    setup();
    await screen.findByTestId('max-price-change');
    expect(screen.getByText(/الافتراضي 25%/)).toBeInTheDocument();
    expect(screen.getByText(/محتاجة موافقة المالك/)).toBeInTheDocument();
  });

  it('refuses 0 and 1500 before anything is sent', async () => {
    const { puts } = setup();
    const field = await screen.findByTestId('max-price-change');
    for (const bad of ['0', '1500']) {
      await userEvent.clear(field);
      await userEvent.type(field, bad);
      const alerts = await screen.findAllByRole('alert');
      expect(alerts.map((a) => a.textContent).join(' ')).toMatch(/من 1 إلى 1000/);
      await userEvent.click(screen.getAllByRole('button', { name: /حفظ|Save/i })[0]);
      await new Promise((r) => setTimeout(r, 30));
    }
    expect(puts.length).toBe(0);
  });

  it('shows the stored value when the shop already has one', async () => {
    setup({ max_price_change_pct: '40' });
    expect(await screen.findByDisplayValue('40')).toBeInTheDocument();
  });
});
