import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { ExpiryDiscountsPanel } from '@/modules/inventory/pages/ExpiryDiscountsPanel';
import { json } from '@/test/helpers';

const USER = { id: 1, username: 'a', full_name_en: 'A', full_name_ar: 'أ', role: 'admin', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: 'a@b.c' };
const ROW = { batch_id: 1, medicine_name_en: 'Panadol', medicine_name_ar: 'بنادول', batch_number: 'LOT5', expiry_date: '2027-01-20', days_left: 50, quantity: 40, avg_daily_sales: 0.2, units_at_risk: 30, selling_price: 100, suggested_discount_pct: 30, suggested_price: 70 };

describe('ExpiryDiscountsPanel', () => {
  let urls: string[];
  beforeEach(() => {
    urls = [];
    localStorage.clear(); localStorage.setItem('pharmacore_token', 'tok'); localStorage.setItem('pharmacore_lang', 'en');
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, USER));
      if (url.includes('expiry-discounts')) { urls.push(url); return Promise.resolve(json(200, { rows: url.includes('days=30') ? [] : [ROW] })); }
      return Promise.resolve(json(200, []));
    }));
  });

  it('shows the suggested discount and reloads when the window changes', async () => {
    render(<AppProvider><ExpiryDiscountsPanel /></AppProvider>);
    expect(await screen.findByText('LOT5')).toBeInTheDocument();
    expect(screen.getByText('30%')).toBeInTheDocument();
    await userEvent.selectOptions(screen.getByLabelText('Look ahead'), '30');
    expect(await screen.findByText(/Nothing is at risk/)).toBeInTheDocument();
    expect(urls.some((u) => u.includes('days=90'))).toBe(true);
  });
});
