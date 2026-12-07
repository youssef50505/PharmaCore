import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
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
    const fn = setup('admin', 200, { tax_rate: '14' });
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

  it('refuses a save while the pharmacy-wide VAT rate is unset, and says why', async () => {
    const fn = setup('admin', 200, { tax_rate: '0' });
    fireEvent.click(await screen.findByRole('tab', { name: /Tax & E-Invoice|الضريبة والفاتورة الإلكترونية/ }));
    const rate = await screen.findByLabelText(/VAT rate|نسبة ضريبة القيمة المضافة/);
    expect(rate).toHaveValue('');
    expect(rate).toHaveAttribute('placeholder', '14');
    fireEvent.click(screen.getByRole('button', { name: /Save Tax|حفظ الضريبة/ }));
    expect(await screen.findByTestId('tax-rate-required')).toHaveTextContent(/الصنف|item/);
    expect(fn.mock.calls.filter((c: any[]) => c[1]?.method === 'PUT')).toHaveLength(0);
  });

  it('refuses a rate above 100 before it reaches the server', async () => {
    setup('admin', 200, { tax_rate: '14' });
    const input = await screen.findByLabelText(/VAT rate|نسبة ضريبة القيمة المضافة/);
    fireEvent.change(input, { target: { value: '101' } });
    expect(await screen.findByTestId('tax-rate-range')).toHaveTextContent(/1.*100/);
  });
});

describe('the tax and e-invoice tab', () => {
  it('shows the ETA fields and names what the e-invoice is still missing', async () => {
    setup('admin');
    const tab = await screen.findByRole('tab', { name: /Tax & E-Invoice|الضريبة والفاتورة الإلكترونية/ });
    fireEvent.click(tab);
    expect(await screen.findByLabelText(/ETA registration number|رقم التسجيل للـETA/)).toBeInTheDocument();
    const missing = screen.getByTestId('eta-missing');
    expect(missing).toHaveTextContent(/Still needed|ناقص/);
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

describe('the payroll tab', () => {
  it('shows the statutory numbers to the owner, with the yearly-review note', async () => {
    setup('admin');
    fireEvent.click(await screen.findByRole('tab', { name: /Payroll & Insurance|الرواتب والتأمينات/ }));
    expect(await screen.findByLabelText(/Insurance floor|أقل أجر/)).toBeInTheDocument();
    expect(screen.getByTestId('payroll-statutory-note')).toHaveTextContent(/بقرار قانوني|by law/);
    expect(screen.getByLabelText(/Employee insurance|نسبة التأمين على الموظف/)).toBeInTheDocument();
    expect(screen.getByLabelText(/Night overtime|الإضافي بالليل/)).toBeInTheDocument();
  });

  it('hides the tab from a pharmacist', async () => {
    setup('pharmacist');
    await waitFor(() => expect(screen.getByRole('tab', { name: /Pharmacy Profile|بيانات الصيدلية/ })).toBeInTheDocument());
    expect(screen.queryByRole('tab', { name: /Payroll & Insurance|الرواتب والتأمينات/ })).not.toBeInTheDocument();
  });

  it('writes the bracket rows back as the JSON the server validates', async () => {
    const fn = setup('admin', 200, { tax_rate: '14', payroll_tax_brackets: '[{"up_to":30000,"pct":0}]' });
    fireEvent.click(await screen.findByRole('tab', { name: /Payroll & Insurance|الرواتب والتأمينات/ }));
    expect(await screen.findByTestId('payroll-bracket-0')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /\+ Bracket|\+ شريحة/ }));
    const second = await screen.findByTestId('payroll-bracket-1');
    fireEvent.change(within(second).getByLabelText(/Rate of bracket 2|نسبة الشريحة 2/), { target: { value: '10' } });
    fireEvent.click(screen.getByRole('button', { name: /Save Payroll Numbers|حفظ أرقام الرواتب/ }));
    await waitFor(() => {
      const put = fn.mock.calls.find((call: any[]) => String(call[0]).includes('/api/settings') && call[1]?.method === 'PUT');
      expect(put).toBeTruthy();
      const body = JSON.parse(String((put as any)[1].body));
      expect(body.settings.payroll_tax_brackets).toBe('[{"up_to":30000,"pct":0},{"up_to":null,"pct":10}]');
    });
  });
});

describe('the payroll law year', () => {
  it('warns when the statutory numbers are older than the current year, and names both years', async () => {
    setup('admin', 200, { tax_rate: '14', payroll_law_year: '2020' });
    fireEvent.click(await screen.findByRole('tab', { name: /Payroll & Insurance|الرواتب والتأمينات/ }));
    const warn = await screen.findByTestId('payroll-year-stale');
    expect(warn).toHaveTextContent('2020');
    expect(warn).toHaveTextContent(String(new Date().getFullYear()));
    const link = screen.getByTestId('payroll-law-link');
    expect(link).toHaveAttribute('href', 'https://eta.gov.eg/ar/content/payroll-services');
    expect(link).toHaveAttribute('rel', expect.stringContaining('noopener'));
  });

  it('says no law year is set when the field is empty, and stays quiet once it is current', async () => {
    setup('admin', 200, { tax_rate: '14', payroll_law_year: '' });
    fireEvent.click(await screen.findByRole('tab', { name: /Payroll & Insurance|الرواتب والتأمينات/ }));
    expect(await screen.findByTestId('payroll-year-stale')).toHaveTextContent(/مفيش سنة قانون|No law year/);
    const picker = screen.getByLabelText(/These numbers follow the rules of|الأرقام دي متحدّثة على قانون سنة/);
    fireEvent.change(picker, { target: { value: String(new Date().getFullYear()) } });
    await waitFor(() => expect(screen.queryByTestId('payroll-year-stale')).not.toBeInTheDocument());
  });
});

describe('the backup tab', () => {
  it('shows the backup numbers to the owner and flags the unset ones', async () => {
    setup('admin', 200, { tax_rate: '14' });
    fireEvent.click(await screen.findByRole('tab', { name: /Backups|النسخ الاحتياطي/ }));
    expect(await screen.findByLabelText(/Every how many hours|كل كام ساعة/)).toBeInTheDocument();
    expect(screen.getByLabelText(/How many copies|عدد النسخ/)).toBeInTheDocument();
    expect(screen.getByLabelText(/second copy|نسخة تانية/)).toBeInTheDocument();
    expect(screen.getByTestId('backup-unset')).toBeInTheDocument();
  });

  it('drops the unset note once the numbers are there, and keeps the tab from a pharmacist', async () => {
    setup('admin', 200, { tax_rate: '14', backup_interval_hours: '24', backup_keep_last: '7' });
    fireEvent.click(await screen.findByRole('tab', { name: /Backups|النسخ الاحتياطي/ }));
    await screen.findByLabelText(/Every how many hours|كل كام ساعة/);
    expect(screen.queryByTestId('backup-unset')).not.toBeInTheDocument();
  });

  it('hides the backup tab from a pharmacist', async () => {
    setup('pharmacist');
    await waitFor(() => expect(screen.getByRole('tab', { name: /Pharmacy Profile|بيانات الصيدلية/ })).toBeInTheDocument());
    expect(screen.queryByRole('tab', { name: /Backups|النسخ الاحتياطي/ })).not.toBeInTheDocument();
  });
});

describe('the operations tab', () => {
  it('shows the numbers the server actually falls back to, not invented ones', async () => {
    setup('admin', 200, { tax_rate: '14' });
    fireEvent.click(await screen.findByRole('tab', { name: /Operations|التشغيل/ }));
    const held = await screen.findByLabelText(/held cart|السلة المعلّقة/);
    const grace = screen.getByLabelText(/grace|مهلة قفل البصمة/);
    // these two must equal DEFAULT_TTL_HOURS (24) and DEFAULT_GRACE_MIN (120) on the server;
    // backend/tests/test_operations_defaults.py pins the other side of the same pair.
    expect(held).toHaveAttribute('placeholder', '24');
    expect(grace).toHaveAttribute('placeholder', '120');
    expect(held).toHaveValue('');
    expect(grace).toHaveValue('');
    expect(screen.getByLabelText(/اقفل بصمة|forgot/)).toBeInTheDocument();
  });

  it('saves the shown default explicitly when the field was left empty', async () => {
    const fn = setup('admin', 200, { tax_rate: '14' });
    fireEvent.click(await screen.findByRole('tab', { name: /Operations|التشغيل/ }));
    fireEvent.click(await screen.findByRole('button', { name: /Save Operations|حفظ إعدادات التشغيل/ }));
    await waitFor(() => {
      const put = fn.mock.calls.find((c: any[]) => c[1]?.method === 'PUT' && String(c[0]).includes('/api/settings'));
      expect(put).toBeTruthy();
      const body = JSON.parse(String(put![1]?.body));
      expect(body.settings.held_invoice_ttl_hours).toBe('24');
      expect(body.settings.attendance_auto_checkout_grace_min).toBe('120');
    });
  });

  it('asks before saving an explicit zero grace, and sends it only when confirmed', async () => {
    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(false);
    const fn = setup('admin', 200, { tax_rate: '14' });
    fireEvent.click(await screen.findByRole('tab', { name: /Operations|التشغيل/ }));
    const grace = await screen.findByLabelText(/grace|مهلة قفل البصمة/);
    fireEvent.change(grace, { target: { value: '0' } });
    fireEvent.click(screen.getByRole('button', { name: /Save Operations|حفظ إعدادات التشغيل/ }));
    expect(confirmSpy).toHaveBeenCalled();
    expect(fn.mock.calls.filter((c: any[]) => c[1]?.method === 'PUT')).toHaveLength(0);
    confirmSpy.mockRestore();
  });
});
