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

  it('shows a loose-only batch with both numbers and their unit', async () => {
    const LOOSE = { batch_id: 2, medicine_name_en: 'Aspirin', medicine_name_ar: 'أسبرين', batch_number: 'LOT9', expiry_date: '2027-01-10', days_left: 40,
      quantity: 0, unit: 'box', loose_units: 5, loose_unit: 'tablet', avg_daily_sales: 0, units_at_risk: 0.167, units_at_risk_unit: 'box_equivalent',
      selling_price: 100, suggested_discount_pct: 20, suggested_price: 80 };
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, USER));
      if (url.includes('expiry-discounts')) return Promise.resolve(json(200, { rows: [LOOSE] }));
      return Promise.resolve(json(200, []));
    }));
    render(<AppProvider><ExpiryDiscountsPanel /></AppProvider>);
    expect(await screen.findByText('LOT9')).toBeInTheDocument();
    expect(screen.getByText('Qty (boxes + tablets)')).toBeInTheDocument();
    expect(screen.getByText('At risk (boxes equivalent)')).toBeInTheDocument();
    expect(screen.getByText(/0\s*boxes/)).toBeInTheDocument();
    expect(screen.getByText(/\+\s*5\s*tablets/)).toBeInTheDocument();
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
