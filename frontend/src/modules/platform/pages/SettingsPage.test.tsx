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
};

function setup(role: string, settingsStatus = 200) {
  const user = {
    id: 7, username: role, full_name_en: 'T', full_name_ar: 'ت', role, branch_id: 1,
    branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: '', permissions: { pages: ['settings'] },
  };
  const fn = vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
    if (url.includes('/api/settings')) return Promise.resolve(json(settingsStatus, settingsStatus === 200 ? SETTINGS : { detail: 'boom' }));
    if (url.includes('/api/security/role-matrix')) return Promise.resolve(json(200, { roles: {}, capabilities: [] }));
    if (url.includes('/api/drivers')) return Promise.resolve(json(200, []));
    return Promise.resolve(json(200, {}));
  });
  vi.stubGlobal('fetch', fn);
  localStorage.setItem('pharmacore_token', 'tok');
  render(<AppProvider><SettingsPage /></AppProvider>);
  return fn;
}

describe('SettingsPage shared device card', () => {
  it('shows the shared device settings to the admin', async () => {
    setup('admin');
    await waitFor(() => expect(screen.getByText(/Shared Device|الجهاز المشترك/)).toBeInTheDocument());
    expect(screen.getByText(/Idle minutes before auto-lock|دقائق الخمول/)).toBeInTheDocument();
    expect(screen.getByDisplayValue('14')).toBeInTheDocument();
  });

  it('hides the shared device card from non-admin roles', async () => {
    setup('cashier');
    await waitFor(() => expect(screen.getByText(/سواقين التوصيل/)).toBeInTheDocument());
    expect(screen.queryByText(/Shared Device \(Session Attendance\)/)).not.toBeInTheDocument();
  });
});

describe('SettingsPage saving before the settings loaded', () => {
  const puts = (fn: ReturnType<typeof setup>) => fn.mock.calls.filter((c: any[]) => c[1]?.method === 'PUT');

  it('does not overwrite real values with defaults when the settings failed to load', async () => {
    localStorage.setItem('pharmacore_lang', 'en');
    const fn = setup('admin', 500);
    const user = userEvent.setup();
    const alertBtn = await screen.findByRole('button', { name: /Save alert rules/ });
    const deviceBtn = await screen.findByRole('button', { name: /Save shared device settings/ });
    await user.click(alertBtn);
    await user.click(deviceBtn);
    expect(puts(fn)).toHaveLength(0);
  });

  it('saves once the settings have loaded', async () => {
    localStorage.setItem('pharmacore_lang', 'en');
    const fn = setup('admin');
    const user = userEvent.setup();
    await screen.findByDisplayValue('14');
    await user.click(await screen.findByRole('button', { name: /Save shared device settings/ }));
    await waitFor(() => expect(puts(fn)).toHaveLength(1));
  });
});
