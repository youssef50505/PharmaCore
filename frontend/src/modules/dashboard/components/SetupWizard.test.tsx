import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { SetupWizard } from '@/modules/dashboard/components/SetupWizard';
import { json } from '@/test/helpers';


function setup() {
  localStorage.setItem('pharmacore_lang', 'ar');
  const calls: { url: string; body?: any; headers?: any }[] = [];
  const user = { id: 1, username: 'owner', role: 'admin', full_name_ar: 'أحمد المالك', full_name_en: 'Ahmed Owner', branch_id: 1, permissions: { pages: [] } };
  const fn = vi.fn((url: string, opts?: any) => {
    if (url.includes('/api/setup/bootstrap')) { calls.push({ url, body: JSON.parse(opts.body), headers: opts.headers }); return Promise.resolve(json(200, { status: 'ok' })); }
    if (url.includes('/api/auth/login')) { calls.push({ url, body: JSON.parse(opts.body) }); return Promise.resolve(json(200, { access_token: 'tok', user })); }
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
    if (url.includes('/api/sessions')) return Promise.resolve(json(200, { session: null }));
    return Promise.resolve(json(200, {}));
  });
  vi.stubGlobal('fetch', fn);
  render(<AppProvider><SetupWizard /></AppProvider>);
  return calls;
}

describe('SetupWizard (Arabic first-run)', () => {
  it('walks 3 steps and bootstraps then signs in', async () => {
    sessionStorage.setItem('pharmacore_setup_code', 'console-code-123');
    const calls = setup();
    // step 1: pharmacy + branch
    fireEvent.change(screen.getByPlaceholderText('اسم الصيدلية بالعربي'), { target: { value: 'صيدلية النور' } });
    fireEvent.change(screen.getByPlaceholderText('اسم الصيدلية بالإنجليزي'), { target: { value: 'El Noor' } });
    fireEvent.click(screen.getByText('التالي'));
    // step 2: owner
    fireEvent.change(screen.getByPlaceholderText('اسم المستخدم'), { target: { value: 'owner' } });
    fireEvent.change(screen.getByPlaceholderText('اسم المالك بالعربي'), { target: { value: 'أحمد المالك' } });
    fireEvent.change(screen.getByPlaceholderText('اسم المالك بالإنجليزي'), { target: { value: 'Ahmed Owner' } });
    fireEvent.change(screen.getByLabelText('كلمة المرور (8 حروف على الأقل)'), { target: { value: 'Str0ng-Pass!' } });
    fireEvent.click(screen.getByText('التالي'));
    // step 3: currency/tax/hours then finish
    fireEvent.change(screen.getByPlaceholderText(/ساعات العمل/), { target: { value: '9ص - 11م' } });
    fireEvent.click(screen.getByText('ابدأ الشغل'));
    await waitFor(() => expect(calls.some((c) => c.url.includes('/api/setup/bootstrap'))).toBe(true));
    const boot = calls.find((c) => c.url.includes('/api/setup/bootstrap'))!.body;
    // the first write carries the one-time code from the server console (#1975)
    expect(calls.find((c) => c.url.includes('/api/setup/bootstrap'))!.headers['X-Setup-Token']).toBe('console-code-123');
    expect(boot.pharmacy_name_ar).toBe('صيدلية النور');
    expect(boot.owner_username).toBe('owner');
    expect(boot.working_hours).toBe('9ص - 11م');
    await waitFor(() => expect(calls.some((c) => c.url.includes('/api/auth/login'))).toBe(true));
  });

  it('sends trimmed text values but the password untouched', async () => {
    const calls = setup();
    fireEvent.change(screen.getByPlaceholderText('اسم الصيدلية بالعربي'), { target: { value: '  صيدلية النور ' } });
    fireEvent.change(screen.getByPlaceholderText('اسم الصيدلية بالإنجليزي'), { target: { value: ' El Noor  ' } });
    fireEvent.click(screen.getByText('التالي'));
    fireEvent.change(screen.getByPlaceholderText('اسم المستخدم'), { target: { value: ' owner ' } });
    fireEvent.change(screen.getByPlaceholderText('اسم المالك بالعربي'), { target: { value: ' أحمد ' } });
    fireEvent.change(screen.getByPlaceholderText('اسم المالك بالإنجليزي'), { target: { value: 'Ahmed ' } });
    fireEvent.change(screen.getByLabelText('كلمة المرور (8 حروف على الأقل)'), { target: { value: ' Str0ng-Pass! ' } });
    fireEvent.click(screen.getByText('التالي'));
    fireEvent.click(screen.getByText('ابدأ الشغل'));
    await waitFor(() => expect(calls.some((c) => c.url.includes('/api/setup/bootstrap'))).toBe(true));
    const boot = calls.find((c) => c.url.includes('/api/setup/bootstrap'))!.body;
    expect(boot.pharmacy_name_ar).toBe('صيدلية النور');
    expect(boot.pharmacy_name_en).toBe('El Noor');
    expect(boot.owner_username).toBe('owner');
    expect(boot.owner_full_name_en).toBe('Ahmed');
    expect(boot.owner_password).toBe(' Str0ng-Pass! ');
  });

  it('warns about a non-English username before the last step', () => {
    setup();
    for (const [ph, v] of [['اسم الصيدلية بالعربي', 'ص'], ['اسم الصيدلية بالإنجليزي', 'P'], ['اسم الفرع الأول بالعربي', 'ف'], ['اسم الفرع الأول بالإنجليزي', 'B']]) {
      fireEvent.change(screen.getByPlaceholderText(ph), { target: { value: v } });
    }
    fireEvent.click(screen.getByText('التالي'));
    fireEvent.change(screen.getByPlaceholderText('اسم المستخدم'), { target: { value: 'يوسف' } });
    fireEvent.change(screen.getByPlaceholderText('اسم المالك بالعربي'), { target: { value: 'يوسف' } });
    fireEvent.change(screen.getByPlaceholderText('اسم المالك بالإنجليزي'), { target: { value: 'Yousef' } });
    fireEvent.change(screen.getByLabelText('كلمة المرور (8 حروف على الأقل)'), { target: { value: 'Str0ng-Pass!' } });
    expect(screen.getByTestId('username-hint')).toBeInTheDocument();
    expect(screen.getByText('التالي')).toBeDisabled();
    fireEvent.change(screen.getByPlaceholderText('اسم المستخدم'), { target: { value: 'yousef' } });
    expect(screen.queryByTestId('username-hint')).toBeNull();
    expect(screen.getByText('التالي')).not.toBeDisabled();
  });

  it('blocks next until required fields are filled', () => {
    setup();
    expect(screen.getByText('التالي')).toBeDisabled();
  });

  /** Fill steps 1 and 2 with valid values so step 3 (currency, tax, hours) is reachable. */
  function reachStep3() {
    for (const [ph, v] of [['اسم الصيدلية بالعربي', 'صيدلية النور'], ['اسم الصيدلية بالإنجليزي', 'El Noor'], ['اسم الفرع الأول بالعربي', 'الرئيسي'], ['اسم الفرع الأول بالإنجليزي', 'Main']]) {
      fireEvent.change(screen.getByPlaceholderText(ph), { target: { value: v } });
    }
    fireEvent.click(screen.getByText('التالي'));
    fireEvent.change(screen.getByPlaceholderText('اسم المستخدم'), { target: { value: 'yousef' } });
    fireEvent.change(screen.getByPlaceholderText('اسم المالك بالعربي'), { target: { value: 'يوسف حسن' } });
    fireEvent.change(screen.getByPlaceholderText('اسم المالك بالإنجليزي'), { target: { value: 'Yousef Hassan' } });
    fireEvent.change(screen.getByLabelText('كلمة المرور (8 حروف على الأقل)'), { target: { value: 'Str0ng-Pass!' } });
    fireEvent.click(screen.getByText('التالي'));
  }

  it('accepts a tax rate typed on an Arabic keyboard (١٤) and sends 14', async () => {
    const calls = setup();
    reachStep3();
    fireEvent.change(screen.getByPlaceholderText(/نسبة الضريبة/), { target: { value: '١٤' } });
    expect(screen.getByText('ابدأ الشغل')).not.toBeDisabled();
    fireEvent.click(screen.getByText('ابدأ الشغل'));
    await waitFor(() => expect(calls.some((c) => c.url.includes('/api/setup/bootstrap'))).toBe(true));
    const boot = calls.find((c) => c.url.includes('/api/setup/bootstrap'))!.body;
    expect(boot.tax_rate).toBe('14');
  });

  it('treats a cleared tax rate as no tax, not as an empty string the server refuses', async () => {
    const calls = setup();
    reachStep3();
    fireEvent.change(screen.getByPlaceholderText(/نسبة الضريبة/), { target: { value: '   ' } });
    expect(screen.getByText('ابدأ الشغل')).not.toBeDisabled();
    fireEvent.click(screen.getByText('ابدأ الشغل'));
    await waitFor(() => expect(calls.some((c) => c.url.includes('/api/setup/bootstrap'))).toBe(true));
    const boot = calls.find((c) => c.url.includes('/api/setup/bootstrap'))!.body;
    expect(boot.tax_rate).toBe('0');
  });

  it('says why it will not finish when the tax rate is not a number (decimal comma)', () => {
    setup();
    reachStep3();
    fireEvent.change(screen.getByPlaceholderText(/نسبة الضريبة/), { target: { value: '14,5' } });
    expect(screen.getByTestId('tax-hint')).toBeInTheDocument();
    expect(screen.getByText('ابدأ الشغل')).toBeDisabled();
  });
});

describe('the setup form reads the refusal code, not the sentence', () => {
  it('tells the owner setup is already done even when the server words it differently', async () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    const user = { id: 1, username: 'owner', role: 'admin', full_name_ar: 'أحمد', full_name_en: 'Ahmed', branch_id: 1, permissions: { pages: [] } };
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/setup/bootstrap')) return Promise.resolve(json(200, { status: 'ok' }));
      if (url.includes('/api/auth/login')) return Promise.resolve(json(409, { detail: 'Setup is already finished.', code: 'setup_already_done' }));
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
      if (url.includes('/api/sessions')) return Promise.resolve(json(200, { session: null }));
      return Promise.resolve(json(200, {}));
    }));
    render(<AppProvider><SetupWizard /></AppProvider>);
    fireEvent.change(screen.getByPlaceholderText('اسم الصيدلية بالعربي'), { target: { value: 'صيدلية النور' } });
    fireEvent.change(screen.getByPlaceholderText('اسم الصيدلية بالإنجليزي'), { target: { value: 'El Noor' } });
    fireEvent.click(screen.getByText('التالي'));
    fireEvent.change(screen.getByPlaceholderText('اسم المستخدم'), { target: { value: 'owner' } });
    fireEvent.change(screen.getByPlaceholderText('اسم المالك بالعربي'), { target: { value: 'أحمد' } });
    fireEvent.change(screen.getByPlaceholderText('اسم المالك بالإنجليزي'), { target: { value: 'Ahmed' } });
    fireEvent.change(screen.getByLabelText('كلمة المرور (8 حروف على الأقل)'), { target: { value: 'Str0ng-Pass!' } });
    fireEvent.click(screen.getByText('التالي'));
    fireEvent.click(screen.getByText('ابدأ الشغل'));
    expect(await screen.findByText('الإعداد اتعمل قبل كده. سجّل دخولك من صفحة الدخول.')).toBeInTheDocument();
  });
});
