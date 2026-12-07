import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { InsurancePage } from '@/modules/finance/pages/InsurancePage';
import { json } from '@/test/helpers';

const ADMIN = { id: 1, username: 'a', full_name_en: 'A', full_name_ar: 'أ', role: 'admin', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: 'a@b.c' };
const CO = { id: 5, name_en: 'MedLife', name_ar: 'ميدلايف', kind: 'insurer', phone: '0100', contact_person: 'Sara', default_coverage_pct: 80, notes: '', is_active: true };
const STMT = { company: CO, lines: [{ claim_id: 1, sale_id: 7, invoice_number: 'INV-7', date: '2026-11-20T10:00:00', customer: 'Mona', member_no: 'M1', invoice_total: 200, coverage_pct: 80, company_share: 160, reversed: 0, settled: 0, outstanding: 160 }], totals: { opening: 0, claimed: 160, reversed: 0, settled: 0, closing: 160, outstanding: 160 }, settlements: [] };

function setup() {
  const writes: { url: string; method: string }[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (init?.method && init.method !== 'GET') { writes.push({ url, method: init.method }); return Promise.resolve(json(200, {})); }
    if (url.includes('/statement')) return Promise.resolve(json(200, STMT));
    if (url.includes('/api/insurance/companies')) return Promise.resolve(json(200, [CO]));
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><InsurancePage /></AppProvider>);
  return writes;
}

describe('InsurancePage (Arabic)', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'ar');
    vi.restoreAllMocks();
  });

  it('shows the Arabic title, form labels, table headings, company name, type and status', async () => {
    setup();
    expect(await screen.findByText('التأمين وحسابات الشركات')).toBeInTheDocument();
    expect(await screen.findByText('ميدلايف')).toBeInTheDocument();
    for (const l of ['الاسم (إنجليزي)', 'الاسم (عربي)', 'نسبة التغطية %', 'التليفون', 'المسؤول']) expect(screen.getByLabelText(l)).toBeInTheDocument();
    for (const h of ['الشركة', 'التغطية', 'التواصل', 'الحالة']) expect(screen.getAllByText(h).length).toBeGreaterThan(0);
    expect(screen.getByText('نشطة')).toBeInTheDocument();
    expect(screen.getAllByText('شركة تأمين').length).toBeGreaterThan(0);
  });

  it('refuses an out-of-range coverage with the Arabic message and sends nothing', async () => {
    const writes = setup();
    await screen.findByText('ميدلايف');
    await userEvent.type(screen.getByLabelText('الاسم (إنجليزي)'), 'Axa');
    fireEvent.change(screen.getByLabelText('نسبة التغطية %'), { target: { value: '120' } });
    await userEvent.click(screen.getByRole('button', { name: 'إضافة شركة' }));
    expect(await screen.findByText('اكتب اسم الشركة ونسبة تغطية بين 0 و100.')).toBeInTheDocument();
    expect(writes).toHaveLength(0);
  });

  it('opens the statement with Arabic totals and claim columns', async () => {
    setup();
    await screen.findByText('ميدلايف');
    await userEvent.click(screen.getByRole('button', { name: 'كشف الحساب' }));
    expect(await screen.findByRole('region', { name: 'كشف حساب الشركة' })).toBeInTheDocument();
    expect(await screen.findByText('INV-7')).toBeInTheDocument();
    for (const l of ['المطالبات', 'مرتجعات', 'المتبقي']) expect(screen.getAllByText(l).length).toBeGreaterThan(0);
    for (const h of ['الفاتورة', 'العميل', 'رقم العضوية', 'حصة الشركة']) expect(screen.getByText(h)).toBeInTheDocument();
  });

  it('blocks a payment bigger than what the company owes, in Arabic, without sending it', async () => {
    const writes = setup();
    await screen.findByText('ميدلايف');
    await userEvent.click(screen.getByRole('button', { name: 'كشف الحساب' }));
    await screen.findByText('INV-7');
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true);
    fireEvent.change(screen.getByLabelText('المبلغ المستلم'), { target: { value: '500' } });
    await userEvent.click(screen.getByRole('button', { name: 'تسجيل الدفعة' }));
    expect(await screen.findByText('المبلغ أكبر من المستحق على الشركة.')).toBeInTheDocument();
    expect(confirm).not.toHaveBeenCalled();
    expect(writes).toHaveLength(0);
  });

  it('asks the Arabic confirm for a valid payment and sends nothing when declined', async () => {
    const writes = setup();
    await screen.findByText('ميدلايف');
    await userEvent.click(screen.getByRole('button', { name: 'كشف الحساب' }));
    await screen.findByText('INV-7');
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);
    fireEvent.change(screen.getByLabelText('المبلغ المستلم'), { target: { value: '100' } });
    await userEvent.click(screen.getByRole('button', { name: 'تسجيل الدفعة' }));
    expect(confirm).toHaveBeenCalledTimes(1);
    expect(String(confirm.mock.calls[0][0])).toMatch(/^تسجيل استلام .+ من ميدلايف؟ بيتخصم من أقدم المطالبات الأول/);
    expect(writes).toHaveLength(0);
  });
});
