import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { RefillRadarPanel } from '@/modules/customers/components/RefillRadarPanel';
import { json } from '@/test/helpers';

const user = { id: 1, username: 'admin', full_name_en: 'A', full_name_ar: 'أ', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { pages: ['customers'] } };
const item = (name: string) => ({ customer_id: 1, name_en: name, name_ar: name, phone: '010', chronic_conditions: '', next_refill_date: '2026-12-10', days_overdue: 0, days_until_due: 3, is_overdue: false, last_sale_id: null, last_sale_date: null, last_medicines: [], whatsapp_url: '' });

// D51: change the window while the first answer is still on the road: the late answer must not replace the list of the window on screen
describe('RefillRadarPanel window race', () => {
  beforeEach(() => { localStorage.clear(); localStorage.setItem('pharmacore_token', 'tok'); localStorage.setItem('pharmacore_lang', 'en'); });
  it('keeps the list of the window that is selected', async () => {
    let release7: (r: Response) => void = () => {};
    const slow7 = new Promise<Response>((res) => { release7 = res; });
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
      if (url.includes('days=7')) return slow7;
      if (url.includes('days=30')) return Promise.resolve(json(200, { items: [item('Window30')], total: 1, days: 30 }));
      return Promise.resolve(json(200, []));
    }));
    render(<AppProvider><RefillRadarPanel /></AppProvider>);
    const u = userEvent.setup();
    await u.selectOptions(await screen.findByLabelText('Refill window'), '30');
    expect(await screen.findByText('Window30')).toBeInTheDocument();
    await act(async () => { release7(json(200, { items: [item('Window7')], total: 1, days: 7 })); await new Promise((r) => setTimeout(r, 20)); });
    expect(screen.queryByText('Window7')).not.toBeInTheDocument();
    expect(screen.getByText('Window30')).toBeInTheDocument();
  });
});
