import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { RecallsPage } from '@/modules/inventory/pages/RecallsPage';

/* #1798: the pack-check answered "Its recall is closed." for a lot closed with `keep`, whose units are still in
   quarantine and unsellable, and never said how much was still held. Three answers now, from data already returned. */

const user = { id: 1, username: 'a', full_name_en: 'A', full_name_ar: 'أ', role: 'admin', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: 'a@b.c' };
const res = (s: number, b: unknown) => new Response(JSON.stringify(b), { status: s, headers: { 'content-type': 'application/json' } });
const batch = (status: string, qty: number) => ({ batch_id: 1, branch_id: 1, branch_name_en: 'Maadi', branch_name_ar: 'المعادي', quantity: qty, loose_units: 0, status, expiry_date: '2027-01-01' });
const recall = (status: string, action: string, held: number | null) => ({ id: 4, medicine_id: 3, medicine_name_en: 'Panadol', medicine_name_ar: 'بنادول', batch_number: 'LOT9', reason: 'Supplier notice', status, close_action: action, units_quarantined: 5, units_held_now: held, loose_quarantined: 0, loose_held_now: 0, created_at: '2026-11-30T10:00:00', closed_at: null });

function stub(lang: string, lookup: any) {
  localStorage.clear();
  localStorage.setItem('pharmacore_token', 'tok');
  localStorage.setItem('pharmacore_lang', lang);
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(res(200, user));
    if (url.includes('/api/recalls/lookup')) return Promise.resolve(res(200, lookup));
    if (url.includes('/api/recalls')) return Promise.resolve(res(200, []));
    return Promise.resolve(res(200, []));
  }));
  render(<AppProvider><RecallsPage /></AppProvider>);
}

async function check(lang: 'ar' | 'en') {
  await userEvent.type(screen.getByLabelText(lang === 'ar' ? 'الباركود' : 'Barcode'), 'QCREC3');
  await userEvent.type(screen.getByLabelText(lang === 'ar' ? 'التشغيلة' : 'Lot'), 'QC-REC-3');
  await userEvent.click(screen.getByRole('button', { name: lang === 'ar' ? 'افحص عبوة' : 'Check a pack' }));
}

describe('the pack-check answers the real state of the lot', () => {
  beforeEach(() => vi.restoreAllMocks());

  it('says a kept lot is still held, and how much', async () => {
    stub('en', { medicine_id: 3, medicine_name_en: 'Panadol', medicine_name_ar: 'بنادول', barcode: 'QCREC3', batch_number: 'QC-REC-3', recall: recall('closed', 'keep', 5), batches: [batch('recalled', 3), batch('recalled', 2)] });
    await check('en');
    expect(await screen.findByText(/units still held in quarantine/)).toBeInTheDocument();
    expect(screen.queryByText(/Its recall is closed/)).toBeNull();
    expect(screen.getByText(/5 units still held/)).toBeInTheDocument();
    expect(screen.getByText('(held in quarantine)')).toBeInTheDocument();
  });

  it('says it in Arabic too', async () => {
    stub('ar', { medicine_id: 3, medicine_name_en: 'Panadol', medicine_name_ar: 'بنادول', barcode: 'QCREC3', batch_number: 'QC-REC-3', recall: recall('closed', 'keep', 5), batches: [batch('recalled', 3), batch('recalled', 2)] });
    await check('ar');
    expect(await screen.findByText(/الوحدات لسه في الحجر/)).toBeInTheDocument();
    expect(screen.getByText(/وحدة لسه محجوزة/)).toBeInTheDocument();
  });

  it('says a released lot went back to sale, with no held figure', async () => {
    stub('en', { medicine_id: 3, medicine_name_en: 'Panadol', medicine_name_ar: 'بنادول', barcode: 'QCREC2', batch_number: 'QC-REC-2', recall: recall('closed', 'release', null), batches: [batch('active', 6)] });
    await check('en');
    expect(await screen.findByText(/released back to sale/)).toBeInTheDocument();
    expect(screen.queryByText(/units still held/)).toBeNull();
  });

  it('says how much an open recall holds', async () => {
    stub('en', { medicine_id: 3, medicine_name_en: 'Panadol', medicine_name_ar: 'بنادول', barcode: 'QCREC1', batch_number: 'QC-REC-1', recall: recall('open', '', 8), batches: [batch('recalled', 8)] });
    await check('en');
    expect(await screen.findByText(/Under an OPEN recall/)).toBeInTheDocument();
    expect(screen.getByText(/8 units still held/)).toBeInTheDocument();
  });
});
