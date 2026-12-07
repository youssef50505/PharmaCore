import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { RecallsPage } from '@/modules/inventory/pages/RecallsPage';

/* Issue #1796: a lot of 5 boxes with 2 shipped to another branch and not received read as "3 and complete" - the
   units on the road were on no shelf, so the sheet did not count them and the pharmacy reported that to the supplier. */

const user = { id: 1, username: 'a', full_name_en: 'A', full_name_ar: 'أ', role: 'admin', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: 'a@b.c' };
const res = (s: number, b: unknown) => new Response(JSON.stringify(b), { status: s, headers: { 'content-type': 'application/json' } });
const HEAD = { id: 4, medicine_id: 3, medicine_name_en: 'Panadol', medicine_name_ar: 'بنادول', batch_number: 'LOT9', reason: 'Supplier notice', status: 'open', close_action: null, units_quarantined: 5, units_held_now: 3, loose_held_now: 0, created_at: '2026-11-30T10:00:00', closed_at: null };
const DETAIL = {
  ...HEAD,
  batches: [{ batch_id: 1, branch_id: 1, branch_name_en: 'Maadi', branch_name_ar: 'المعادي', quantity_at_recall: 3, quantity_now: 3, batch_status: 'recalled' }],
  sold_from_lot: [],
  lot_totals: { sold: { boxes: 0, loose: 0, tablets: 0 }, returned: { boxes: 0, loose: 0, tablets: 0 }, still_out: { boxes: 0, loose: 0, tablets: 0 } },
  in_transit: [{ to_branch_id: 2, transfer_numbers: ['TR-1796-1'], to_branch_name_en: 'Nasr City', to_branch_name_ar: 'مدينة نصر', boxes: 2, loose: 0, tablets: 40 }],
  units_in_transit: { boxes: 2, loose: 0, tablets: 40 },
  units_accounted_now: { boxes: 5, loose: 0, tablets: 100 },
};

function stub(lang: string) {
  localStorage.clear();
  localStorage.setItem('pharmacore_token', 'tok');
  localStorage.setItem('pharmacore_lang', lang);
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(res(200, user));
    if (/\/api\/recalls\/\d+/.test(url)) return Promise.resolve(res(200, DETAIL));
    if (url.includes('/api/recalls')) return Promise.resolve(res(200, [HEAD]));
    return Promise.resolve(res(200, []));
  }));
}

describe('the recall sheet counts what is on the road', () => {
  beforeEach(() => { vi.restoreAllMocks(); });

  it('lists the transfer, the branch and the units on the way', async () => {
    stub('en');
    const { container } = render(<AppProvider><RecallsPage /></AppProvider>);
    await screen.findByText('LOT9');
    await userEvent.click(screen.getByRole('button', { name: 'Details' }));
    expect(await screen.findByText('TR-1796-1')).toBeInTheDocument();
    expect(container.textContent).toContain('In transit, not received yet');
    expect(container.textContent).toContain('Nasr City');
    // the header says both halves and their total, not "3" alone
    expect(container.textContent).toContain('On the shelf: 3 + in transit: 2 (to Nasr City) = the lot is answerable for: 5');
  });

  it('says it in Arabic too', async () => {
    stub('ar');
    const { container } = render(<AppProvider><RecallsPage /></AppProvider>);
    await screen.findByText('LOT9');
    await userEvent.click(screen.getByRole('button', { name: 'التفاصيل' }));
    expect(await screen.findByText('TR-1796-1')).toBeInTheDocument();
    expect(container.textContent).toContain('في الطريق، لسه مااتستلمتش');
    expect(container.textContent).toContain('مدينة نصر');
    // "الآن" at 12px read as "الن" in a screenshot: the madda over the alef disappeared, so the header says the word
    // the rest of the panel speaks ("دلوقتي"), which carries no mark to lose (#1796 review)
    expect(container.textContent).toContain('دلوقتي');
  });
});
