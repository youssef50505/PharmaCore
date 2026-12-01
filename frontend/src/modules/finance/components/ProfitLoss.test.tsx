import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { ProfitLoss } from '@/modules/finance/components/ProfitLoss';

const user = (role: string) => ({ id: 1, username: role, full_name_en: 'U', full_name_ar: 'م', role, branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' });
const PNL = {
  month: '2026-11', invoices: 2, revenue: 150.3, cogs: 90.15, gross_profit: 60.15, gross_margin_pct: 40, total_expenses: 60.4, net_profit: -0.25, net_margin_pct: -0.2,
  expenses: [{ category: 'rent', amount: 30.3 }, { category: 'utilities', amount: 30.1 }],
  info: { refunded_count: 1, refunded_total: 999, tax_collected: 10.1, refunds_total: 999, payroll_monthly_estimate: 5000, payroll_not_recorded: 4980, payroll_estimated: true, payroll_estimate_deducted: 4980, net_profit_before_estimated_payroll: 100 },
  previous: { month: '2026-10', revenue: 80, gross_profit: 40, net_profit: 10, revenue_change_pct: 87.9, gross_profit_change_pct: 50, net_profit_change_pct: -102.5 },
};
const json = (b: unknown) => new Response(JSON.stringify(b), { status: 200, headers: { 'content-type': 'application/json' } });

function setup(role: string) {
  const urls: string[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    urls.push(url);
    if (url.includes('/api/auth/me')) return Promise.resolve(json(user(role)));
    if (url.includes('/api/reports/profit-loss')) return Promise.resolve(json(PNL));
    return Promise.resolve(json([]));
  }));
  render(<AppProvider><ProfitLoss /></AppProvider>);
  return urls;
}

describe('ProfitLoss', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'ar');
  });

  it('shows the lines, the comparison and the unrecorded payroll warning to the owner', async () => {
    setup('admin');
    expect(await screen.findByText('الأرباح والخسائر الشهرية', { selector: 'h3' })).toBeInTheDocument();
    expect(screen.getByText('الإيجار')).toBeInTheDocument();
    expect(screen.getByText(/\+٨٧٫٩٪/)).toBeInTheDocument();
    expect(screen.getByText(/مرتبات الشهر لسه ما اتسجلتش/)).toBeInTheDocument();
  });

  it('shows counts and the month headers in Arabic-Indic digits, like the money cells', async () => {
    setup('admin');
    expect(await screen.findByText(/الإيرادات \(٢ فاتورة\)/)).toBeInTheDocument();
    expect(screen.getByText(/٢٠٢٦-١١/)).toBeInTheDocument();
    expect(screen.getByText(/عن .*٢٠٢٦-١٠/)).toBeInTheDocument();
    expect(screen.getByText(/١ فاتورة مرتجعة/)).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/\(2 فاتورة\)|عن 2026/);
  });

  it('labels purchase, backup and damage-loss expenses in Arabic instead of showing the raw keys', async () => {
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(user('admin')));
      if (url.includes('/api/reports/profit-loss')) return Promise.resolve(json({
        ...PNL,
        expenses: [{ category: 'damage_loss', amount: 12.5 }, { category: 'purchase', amount: 40 }, { category: 'backup', amount: 10 }],
      }));
      return Promise.resolve(json([]));
    }));
    render(<AppProvider><ProfitLoss /></AppProvider>);
    expect(await screen.findByText('التالف والفاقد')).toBeInTheDocument();
    expect(screen.getByText('مشتريات')).toBeInTheDocument();
    expect(screen.getByText('نسخ احتياطي')).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/damage_loss|purchase|backup/);
  });

  it('never calls the endpoint for a non-owner', async () => {
    const urls = setup('pharmacist');
    await new Promise((r) => setTimeout(r, 50));
    expect(urls.some((u) => u.includes('profit-loss'))).toBe(false);
  });
});
