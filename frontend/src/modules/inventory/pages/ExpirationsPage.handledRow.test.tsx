import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { ExpirationsPage } from '@/modules/inventory/pages/ExpirationsPage';
import { json } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
const row = (id: number, name: string) => ({
  id, medicine_id: id, batch_number: `A-${id}`, quantity: 4, expiry_date: '2026-01-01', days_left: -30,
  medicine_name_en: name, medicine_name_ar: name, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', cost_value: 10,
  supplier_name: 'Alpha Pharma',  // a lot with a supplier: the return needs no picker here (#1922)
});
const FIRST = row(11, 'Aspirin');
const SECOND = row(12, 'Ibuprofen');

// the page refreshes after an action; while that refresh is still in flight the batch it just
// handled must already be gone, or a pharmacist can press Dispose on a batch they just returned
// and gets a red "Batch already has zero stock." instead of the batch leaving the table
describe('ExpirationsPage after an action, before the refresh lands', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
    vi.restoreAllMocks();
  });

  it('drops the returned batch from the table while the reload is still pending', async () => {
    let listCalls = 0;
    let releaseReload: (v: any) => void = () => {};
    const reloadPending = new Promise((resolve) => { releaseReload = resolve; });
    const posts: string[] = [];
    vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (init?.method === 'POST') { posts.push(url); return Promise.resolve(json(200, {})); }
      if (url.includes('/api/expirations')) {
        listCalls += 1;
        // the first load paints both batches; every reload after the action hangs, which is the
        // slow-refresh window the pharmacist actually sees in production
        if (listCalls === 1) {
          return Promise.resolve(json(200, { counts: { expired: 2 }, buckets: { expired: [FIRST, SECOND], critical_30: [], warning_90: [], safe: [] } }));
        }
        return reloadPending;
      }
      return Promise.resolve(json(200, []));
    }));
    vi.spyOn(window, 'confirm').mockReturnValue(true);

    render(<AppProvider><ExpirationsPage /></AppProvider>);
    await screen.findByText('Aspirin');

    await userEvent.click(screen.getAllByRole('button', { name: 'Return' })[0]);
    expect(await screen.findByText('Batch returned to supplier')).toBeInTheDocument();
    expect(posts).toHaveLength(1);

    await waitFor(() => expect(screen.queryByText('Aspirin')).not.toBeInTheDocument());
    // the batch that was not touched is still there, and it is now the first row's turn
    expect(screen.getByText('Ibuprofen')).toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: 'Dispose' })).toHaveLength(1);
    expect(posts).toHaveLength(1);
    releaseReload(json(200, { counts: { expired: 1 }, buckets: { expired: [SECOND], critical_30: [], warning_90: [], safe: [] } }));
  });
});
