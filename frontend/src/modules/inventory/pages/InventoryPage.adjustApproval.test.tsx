import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { InventoryPage } from '@/modules/inventory/pages/InventoryPage';
import { json } from '@/test/helpers';

/* #1803: the adjustment screen used to book a write-off or a gain of any size with no owner approval, while the same
   amount typed as a stock count waited. The refusal is a sentence the pharmacist has to be able to read. */

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
const BATCH = { id: 1, medicine_id: 1, branch_id: 1, batch_number: 'B1', quantity: 150, loose_units: 0, units_per_box: 10, purchase_price: 20, cost_value: 3000, expiry_date: '2027-01-01', medicine_name_en: 'Panadol', medicine_name_ar: 'بنادول', name_en: 'Panadol', name_ar: 'بنادول', branch_name_en: 'Main', branch_name_ar: 'الرئيسي' };
const OVERVIEW = { valuation: {}, batches: [BATCH], reorder_suggestions: [], movements: [] };
const AR = 'الشطب ده بقيمة 3000.00 بسعر التكلفة، أعلى من حد المالك (500 جنيه أو 10%). سجّله كجرد مخزون عشان المالك يوافق عليه.';

function setup(lang: string, detail: string) {
  localStorage.clear();
  localStorage.setItem('pharmacore_lang', lang);
  localStorage.setItem('pharmacore_token', 'tok');
  vi.stubGlobal('fetch', vi.fn((url: string, o?: RequestInit) => {
    const method = (o?.method || 'GET').toUpperCase();
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (url.includes('/api/inventory/adjust') && method === 'POST') {
      return Promise.resolve(json(400, { detail, code: 'adjustment_needs_approval' }));
    }
    if (url.includes('/api/inventory/overview')) return Promise.resolve(json(200, OVERVIEW));
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><InventoryPage /></AppProvider>);
}

async function submitAdjust(lang: 'ar' | 'en') {
  await screen.findByText(lang === 'ar' ? 'بنادول' : 'Panadol');
  await userEvent.click(screen.getByRole('button', { name: lang === 'ar' ? /تسوية/ : /Adjust/ }));
  const selects = await screen.findAllByRole('combobox');
  fireEvent.change(selects[0], { target: { value: '1' } });
  fireEvent.change(selects[1], { target: { value: 'adjustment_out' } });
  const boxes = screen.getAllByRole('textbox');
  fireEvent.change(boxes[0], { target: { value: '150' } });
  fireEvent.change(boxes[1], { target: { value: 'count correction' } });
  await userEvent.click(screen.getByRole('button', { name: lang === 'ar' ? 'تأكيد التسوية' : 'Apply Stock Adjustment' }));
}

describe('the adjustment screen shows the owner-limit refusal', () => {
  beforeEach(() => vi.restoreAllMocks());

  it('says it in Arabic, with the amount', async () => {
    setup('ar', AR);
    await submitAdjust('ar');
    expect(await screen.findByText(new RegExp('أعلى من حد المالك'))).toBeInTheDocument();
    expect(screen.getByText(new RegExp('3000.00'))).toBeInTheDocument();
  });

  it('says it in English too', async () => {
    setup('en', "This write-off is worth 3000.00 at cost, over the owner's limit (500 EGP or 10%). Record it as a stock count for the owner to approve.");
    await submitAdjust('en');
    expect(await screen.findByText(new RegExp("over the owner's limit"))).toBeInTheDocument();
  });
});
