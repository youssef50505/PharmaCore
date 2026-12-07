import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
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

function setup(role: string, settingsStatus = 200, overrides: Record<string, string> = {}) {
  const user = {
    id: 7, username: role, full_name_en: 'T', full_name_ar: 'ت', role, branch_id: 1,
    branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: '', permissions: { pages: ['settings'] },
  };
  const fn = vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
    if (url.includes('/api/settings')) return Promise.resolve(json(settingsStatus, settingsStatus === 200 ? { ...SETTINGS, ...overrides } : { detail: 'boom' }));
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

describe('SettingsPage numeric fields', () => {
  it('turns Arabic-Indic digits into ASCII before saving', async () => {
    localStorage.setItem('pharmacore_lang', 'en');
    const fn = setup('admin');
    const user = userEvent.setup();
    const field = await screen.findByLabelText(/Near-Expiry Warning Window/);
    fireEvent.change(field, { target: { value: '٧٥' } });
    expect(field).toHaveValue('75');
    const fee = screen.getByLabelText(/E-wallet fee/);
    fireEvent.change(fee, { target: { value: '٢.٥' } });
    expect(fee).toHaveValue('2.5');
    await user.click(screen.getByRole('button', { name: /Save Settings/ }));
    await waitFor(() => {
      const put = fn.mock.calls.find((c: any[]) => c[1]?.method === 'PUT' && String(c[0]).includes('/api/settings'));
      expect(put).toBeTruthy();
      const body = JSON.parse(String(put![1]?.body));
      expect(body.settings.near_expiry_days).toBe('75');
      expect(body.settings.wallet_fee_pct).toBe('2.5');
    });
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

describe('the VAT rate field', () => {
  it('shows the rate in force and says it applies to new invoices only', async () => {
    setup('admin', 200, { tax_rate: '14' });
    const input = await screen.findByLabelText(/VAT rate|نسبة ضريبة القيمة المضافة/);
    expect(input).toHaveValue('14');
    expect(screen.getByText(/new invoices only|الفواتير الجديدة بس/)).toBeInTheDocument();
  });

  it('refuses a rate above 100 before it reaches the server', async () => {
    setup('admin', 200, { tax_rate: '14' });
    const input = await screen.findByLabelText(/VAT rate|نسبة ضريبة القيمة المضافة/);
    fireEvent.change(input, { target: { value: '101' } });
    expect(await screen.findByRole('alert')).toHaveTextContent(/0.*100/);
  });
});

describe('the tax and e-invoice tab', () => {
  it('shows the ETA fields and names what the e-invoice is still missing', async () => {
    setup('admin');
    const tab = await screen.findByRole('tab', { name: /Tax & E-Invoice|الضريبة والفاتورة الإلكترونية/ });
    fireEvent.click(tab);
    expect(await screen.findByLabelText(/ETA registration number|رقم التسجيل للـETA/)).toBeInTheDocument();
    const missing = screen.getByTestId('eta-missing');
    expect(missing).toHaveTextContent(/Missing|ناقص/);
    expect(missing).toHaveTextContent(/tax registration number|رقم التسجيل الضريبي/);
    expect(missing).toHaveTextContent(/POS serial|سيريال الكاشير/);
  });

  it('refuses an ETA registration number that is not nine digits, before the save', async () => {
    setup('admin');
    fireEvent.click(await screen.findByRole('tab', { name: /Tax & E-Invoice|الضريبة والفاتورة الإلكترونية/ }));
    const rin = await screen.findByLabelText(/ETA registration number|رقم التسجيل للـETA/);
    fireEvent.change(rin, { target: { value: '12345678' } });
    expect(await screen.findByRole('alert')).toHaveTextContent(/9 digits|9 أرقام/);
  });
});
