import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { ReportsPage } from '@/modules/reports/pages/ReportsPage';
import { json } from '@/test/helpers';

vi.mock('@/modules/finance/components/ProfitLoss', () => ({ ProfitLoss: () => null }));
vi.mock('@/modules/inventory/components/ProductMovement', () => ({ ProductMovement: () => null }));

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };

describe('ReportsPage request cancellation', () => {
  beforeEach(() => {
    vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} });
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'ar');
    localStorage.setItem('pharmacore_token', 'tok');
  });

  it('aborts the analytics request when the screen is left, so a late answer cannot overwrite newer data', async () => {
    const signals: Record<string, AbortSignal | undefined> = {};
    vi.stubGlobal('fetch', vi.fn((url: string, o?: RequestInit) => {
      if (url.includes('/api/reports/analytics')) {
        signals.analytics = o?.signal as AbortSignal;
        return new Promise(() => {}); // never answers
      }
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      return Promise.resolve(json(200, []));
    }));
    const { unmount } = render(<AppProvider><ReportsPage /></AppProvider>);
    await waitFor(() => expect(signals.analytics).toBeTruthy());
    expect(signals.analytics!.aborted).toBe(false);
    unmount();
    expect(signals.analytics!.aborted).toBe(true);
  });

  it('aborts branch comparison and expiry-by-branch (and employee sales when shown) when the screen is left', async () => {
    const signals: Record<string, AbortSignal | undefined> = {};
    vi.stubGlobal('fetch', vi.fn((url: string, o?: RequestInit) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      for (const k of ['branch-comparison', 'employee-sales', 'expiry-by-branch']) {
        if (url.includes(k)) { signals[k] = o?.signal as AbortSignal; return new Promise(() => {}); }
      }
      return Promise.resolve(json(200, []));
    }));
    const { unmount } = render(<AppProvider><ReportsPage /></AppProvider>);
    await waitFor(() => expect(signals['branch-comparison'] && signals['expiry-by-branch']).toBeTruthy());
    unmount();
    for (const sig of Object.values(signals)) expect(sig!.aborted).toBe(true);
  });

  it('shows the period change in Arabic digits', async () => {
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (url.includes('/api/reports/analytics')) return Promise.resolve(json(200, { summary: { total_sales: 10 }, change_pct: { total_sales: 12.5 }, daily: [] }));
      return Promise.resolve(json(200, []));
    }));
    const { findByText } = render(<AppProvider><ReportsPage /></AppProvider>);
    expect(await findByText(/١٢٫٥٪/, undefined, { timeout: 5000 })).toBeInTheDocument();
  });

  it('writes the previous-period range as formatted dates (Arabic digits), not raw ISO text that RTL scrambles', async () => {
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (url.includes('/api/reports/analytics')) {
        return Promise.resolve(json(200, {
          summary: { total_sales: 10 }, change_pct: { total_sales: 1 }, daily: [],
          previous_period: { date_from: '2026-10-03', date_to: '2026-11-01', total_sales: 0, total_profit: 0, total_transactions: 0, avg_ticket: 0 },
        }));
      }
      return Promise.resolve(json(200, []));
    }));
    const { findByText, queryByText } = render(<AppProvider><ReportsPage /></AppProvider>);
    // each date is isolated left-to-right (U+2066 ... U+2069) so RTL cannot reorder it; the assertion is about the
    // Arabic-Indic digits and the order, so the invisible controls are allowed for between the groups
    expect(await findByText(/٠٣.{1,3}١٠.{1,3}٢٠٢٦[\u2066-\u2069\s]*→[\u2066-\u2069\s]*٠١.{1,3}١١.{1,3}٢٠٢٦/, undefined, { timeout: 5000 })).toBeInTheDocument();
    expect(queryByText(/2026-10-03/)).toBeNull();
  });
});
