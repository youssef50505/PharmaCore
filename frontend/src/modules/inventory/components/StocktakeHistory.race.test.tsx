import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { StocktakeHistory } from '@/modules/inventory/components/StocktakeHistory';
import { json } from '@/test/helpers';

const user = { id: 1, username: 'admin', full_name_en: 'A', full_name_ar: 'أ', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { pages: ['inventory'] } };
const list = [
  { id: 1, created_at: '2026-11-20T10:00:00', created_by_en: 'A', created_by_ar: 'أ', lines_counted: 1, lines_with_variance: 0, variance_units: 0 },
  { id: 2, created_at: '2026-11-21T10:00:00', created_by_en: 'A', created_by_ar: 'أ', lines_counted: 1, lines_with_variance: 0, variance_units: 0 },
];
const detail = (id: number, name: string) => ({ id, lines: [{ batch_id: id, medicine_name_en: name, medicine_name_ar: name, batch_number: `B${id}`, system_quantity: 5, counted_quantity: 5, variance: 0 }] });

// D49: open count #1, then #2 before #1 has loaded: the late answer for #1 must not fill the panel of #2
describe('StocktakeHistory detail race', () => {
  beforeEach(() => { localStorage.clear(); localStorage.setItem('pharmacore_token', 'tok'); localStorage.setItem('pharmacore_lang', 'en'); });
  it('shows the detail of the count that is open, not of a slower earlier click', async () => {
    let release1: (r: Response) => void = () => {};
    const slow1 = new Promise<Response>((res) => { release1 = res; });
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
      if (url.includes('/api/inventory/stocktakes/1')) return slow1;
      if (url.includes('/api/inventory/stocktakes/2')) return Promise.resolve(json(200, detail(2, 'SecondDrug')));
      if (url.includes('/api/inventory/stocktakes')) return Promise.resolve(json(200, list));
      return Promise.resolve(json(200, []));
    }));
    render(<AppProvider><StocktakeHistory refreshKey={0} /></AppProvider>);
    const u = userEvent.setup();
    await u.click(await screen.findByText(/#1 /));
    await u.click(await screen.findByText(/#2 /));
    expect(await screen.findByText('SecondDrug')).toBeInTheDocument();
    await act(async () => { release1(json(200, detail(1, 'FirstDrug'))); await new Promise((r) => setTimeout(r, 20)); });
    expect(screen.queryByText('FirstDrug')).not.toBeInTheDocument();
    expect(screen.getByText('SecondDrug')).toBeInTheDocument();
  });
});
