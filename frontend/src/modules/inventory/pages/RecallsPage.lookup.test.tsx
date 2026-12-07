/** The pack-check answers three different papers, and never calls held stock "closed" (#1798). */
import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { RecallsPage } from '@/modules/inventory/pages/RecallsPage';

const user = { id: 1, username: 'a', full_name_en: 'A', full_name_ar: 'أ', role: 'admin', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: 'a@b.c' };
const res = (s: number, b: unknown) => new Response(JSON.stringify(b), { status: s, headers: { 'content-type': 'application/json' } });

const batch = (status: string) => ({ batch_id: 1, branch_name_en: 'Maadi', branch_name_ar: 'المعادي', quantity: 3, loose_units: 0, status });

function stubLookup(recall: any, batches: any[]) {
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(res(200, user));
    if (url.includes('/api/recalls/lookup')) return Promise.resolve(res(200, { medicine_name_en: 'Panadol', medicine_name_ar: 'بنادول', recall, batches }));
    if (url.includes('/api/recalls')) return Promise.resolve(res(200, []));
    if (url.includes('/api/medicines')) return Promise.resolve(res(200, [{ id: 3, name_en: 'Panadol', name_ar: 'بنادول' }]));
    return Promise.resolve(res(200, []));
  }));
}

async function check() {
  render(<AppProvider><RecallsPage /></AppProvider>);
  await userEvent.type(await screen.findByLabelText('Barcode'), '6221001999022');
  await userEvent.type(screen.getByLabelText('Lot'), 'LOT-A');
  await userEvent.click(screen.getByRole('button', { name: 'Check a pack' }));
}

describe('RecallsPage pack check', () => {
  beforeEach(() => { localStorage.clear(); localStorage.setItem('pharmacore_token', 'tok'); localStorage.setItem('pharmacore_lang', 'en'); vi.restoreAllMocks(); });

  it('says a kept lot is still in quarantine and how much is held, never just "closed"', async () => {
    stubLookup({ id: 4, status: 'closed', reason: 'Supplier notice', close_action: 'keep', units_quarantined: 5,
                 units_held_now: 5, loose_held_now: 0, created_at: '2026-11-30T10:00:00' }, [batch('recalled')]);
    await check();
    expect(await screen.findByText(/STILL in quarantine/i)).toBeInTheDocument();
    expect(screen.queryByText(/Its recall is closed/i)).toBeNull();
    expect(screen.getByText(/still held: 5/)).toBeInTheDocument();
    expect(screen.getByText(/1 still recalled/)).toBeInTheDocument();
  });

  it('says a released lot went back on sale', async () => {
    stubLookup({ id: 5, status: 'closed', reason: 'Supplier notice', close_action: 'release', units_quarantined: 5,
                 units_held_now: null, created_at: '2026-11-30T10:00:00' }, [batch('active')]);
    await check();
    expect(await screen.findByText(/released back to sale/i)).toBeInTheDocument();
    expect(screen.queryByText(/STILL in quarantine/i)).toBeNull();
  });

  it('says an open recall is open, with what is still held', async () => {
    stubLookup({ id: 6, status: 'open', reason: 'Supplier notice', close_action: '', units_quarantined: 8,
                 units_held_now: 8, loose_held_now: 0, created_at: '2026-11-30T10:00:00' }, [batch('recalled')]);
    await check();
    expect(await screen.findByText(/Under an OPEN recall/i)).toBeInTheDocument();
    expect(screen.getByText(/still held: 8/)).toBeInTheDocument();
  });
});
