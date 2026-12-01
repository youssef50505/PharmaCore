import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { ExpirationsPage } from '@/modules/inventory/pages/ExpirationsPage';
import { json } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
const ROW = {
  id: 11, medicine_id: 11, batch_number: 'B2418-EXP', quantity: 7, expiry_date: '2026-11-01', days_left: -30,
  medicine_name_en: 'Telfast', medicine_name_ar: 'تلفاست', name_en: 'Telfast', name_ar: 'تلفاست', cost_value: 826, branch_name_en: 'Main', branch_name_ar: 'الرئيسي',
};
const DATA = { counts: { expired: 12, expired_value: 826 }, buckets: { expired: [ROW], critical_30: [], warning_90: [], safe: [] } };

function setup(lang: 'en' | 'ar') {
  localStorage.clear();
  localStorage.setItem('pharmacore_lang', lang);
  localStorage.setItem('pharmacore_token', 'tok');
  const confirmSpy = vi.fn(() => false);
  vi.stubGlobal('confirm', confirmSpy);
  vi.stubGlobal('fetch', vi.fn((url: string, o?: RequestInit) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (url.includes('/api/expirations')) {
      if ((o?.method || 'GET').toUpperCase() === 'POST') return Promise.resolve(json(200, {}));
      return Promise.resolve(json(200, DATA));
    }
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><ExpirationsPage /></AppProvider>);
  return confirmSpy;
}

describe('Expirations Arabic localization', () => {
  beforeEach(() => vi.restoreAllMocks());

  it('shows Arabic-Indic digits for KPI counts, quantity and dates in Arabic mode', async () => {
    setup('ar');
    await screen.findByText('تلفاست');
    expect(screen.getByText('١٢')).toBeInTheDocument(); // KPI count 12
    expect(screen.getByText('٧')).toBeInTheDocument(); // row quantity 7
    expect(screen.getByText(/٢٠٢٦/)).toBeInTheDocument(); // expiry date localized (Arabic-Indic year)
    expect(screen.getByText(/منذ ٣٠ يوم/)).toBeInTheDocument();
    expect(screen.queryByText('2026-11-01')).toBeNull();
  });

  it('asks the dispose confirmation in Arabic in Arabic mode', async () => {
    const confirmSpy = setup('ar');
    await userEvent.click(await screen.findByRole('button', { name: 'إعدام' }));
    expect(confirmSpy).toHaveBeenCalledWith(expect.stringMatching(/تأكيد إعدام/));
  });

  it('keeps Western digits and English confirmations in English mode', async () => {
    const confirmSpy = setup('en');
    await screen.findByText('Telfast');
    expect(screen.getByText('12')).toBeInTheDocument();
    expect(screen.getByText('7')).toBeInTheDocument();
    expect(screen.getByText(/30d ago/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Dispose' }));
    expect(confirmSpy).toHaveBeenCalledWith(expect.stringMatching(/Confirm disposing/));
  });
});
