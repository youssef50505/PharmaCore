/**
 * #2347: the settings screen no longer offers the batch-price policy.
 *
 * The policy was retired rather than completed, so the field that used to be a select with two options is a single
 * statement of the one policy that is left. The point of this test is that the retired option cannot come back as a
 * choice: no control on the screen offers it, and the value the screen saves is still the surviving one.
 */
import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { SettingsPage } from '@/modules/platform/pages/SettingsPage';
import { json } from '@/test/helpers';

const SETTINGS = {
  shared_device_mode: 'false',
  session_pin_required: 'false',
  session_idle_lock_minutes: '10',
  session_idle_grace_minutes: '2',
  session_max_hours: '14',
  pricing_policy: 'default_price',
};

function setup(settings: Record<string, string> = SETTINGS, lang: 'en' | 'ar' = 'en') {
  const user = {
    id: 7, username: 'admin', full_name_en: 'T', full_name_ar: 'ت', role: 'admin', branch_id: 1,
    branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: '', permissions: { pages: ['settings'] },
  };
  const fn = vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
    if (url.includes('/api/settings')) return Promise.resolve(json(200, settings));
    if (url.includes('/api/security/role-matrix')) return Promise.resolve(json(200, { roles: {}, capabilities: [] }));
    if (url.includes('/api/drivers')) return Promise.resolve(json(200, []));
    return Promise.resolve(json(200, {}));
  });
  vi.stubGlobal('fetch', fn);
  localStorage.setItem('pharmacore_token', 'tok');
  localStorage.setItem('pharmacore_lang', lang);
  render(<AppProvider><SettingsPage /></AppProvider>);
  return fn;
}

describe('SettingsPage selling price policy (#2347)', () => {
  it('shows the one policy that is left, as text, and offers no choice', async () => {
    setup();
    await waitFor(() => expect(screen.getByText('Selling price policy')).toBeInTheDocument());
    expect(screen.getByText('Fixed medicine price')).toBeInTheDocument();
    // the retired policy is not on the screen in any form a cashier could pick
    expect(screen.queryByText(/Batch price/)).not.toBeInTheDocument();
    const field = document.getElementById('set-field-8');
    expect(field).not.toBeNull();
    expect(field!.tagName).not.toBe('SELECT');
    expect(field!.querySelector('option')).toBeNull();
  });

  it('says the same thing in Arabic, without the retired option', async () => {
    setup(SETTINGS, 'ar');
    await waitFor(() => expect(screen.getByText('سياسة تسعير البيع')).toBeInTheDocument());
    expect(screen.getByText('سعر الدواء الثابت')).toBeInTheDocument();
    expect(screen.queryByText(/سعر التشغيلة/)).not.toBeInTheDocument();
  });

  it('saves the surviving policy in the payload when the owner saves the page', async () => {
    const fn = setup();
    const user = userEvent.setup();
    await waitFor(() => expect(screen.getByText('Selling price policy')).toBeInTheDocument());
    await user.click(await screen.findByRole('button', { name: /Save Settings/ }));
    await waitFor(() => {
      const put = fn.mock.calls.find((c: any[]) => c[1]?.method === 'PUT' && String(c[0]).includes('/api/settings'));
      expect(put).toBeTruthy();
      const body = JSON.parse(String(put![1]?.body));
      expect(body.settings.pricing_policy).toBe('default_price');
      expect(JSON.stringify(body)).not.toContain('batch_price');
    });
  });
});
