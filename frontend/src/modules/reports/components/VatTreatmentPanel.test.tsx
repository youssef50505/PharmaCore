import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { VatTreatmentPanel } from '@/modules/reports/components/VatTreatmentPanel';
import { json } from '@/test/helpers';

const DATA = {
  window: { from: '2026-09-09', to: '2026-12-07', days: 90 },
  unclassified: 2,
  candidates: [{
    id: 7, name_en: 'PANADOL EXTRA', name_ar: 'بنادول اكسترا', barcode: 'PHC-1', category: 'Analgesics',
    egs_tax_code: 'EG-100001-01', hints: ['medicine_group_code', 'medicine_category'], sold_lines: 3, turnover: 300,
  }],
  owner_manual: { lines: 1, turnover: 120 },
  classified: { exempt: 0, zero: 0 },
};

describe('VatTreatmentPanel (#1683)', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'ar');
    localStorage.setItem('pharmacore_token', 'tok');
  });

  it('shows the items still unclassified and the owner-manual figures the VAT report uses', async () => {
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, { id: 1, role: 'admin', branch_id: 1 }));
      if (url.includes('/api/catalog/vat-treatment')) return Promise.resolve(json(200, DATA));
      return Promise.resolve(json(200, {}));
    }));
    const { findByTestId } = render(<AppProvider><VatTreatmentPanel /></AppProvider>);
    expect((await findByTestId('vat-unclassified')).textContent).toBe('٢');
    expect((await findByTestId('vat-owner-manual')).textContent).toBe('١');
    expect((await findByTestId('vat-row-7')).textContent).toContain('بنادول اكسترا');
  });

  it('saves one item at a time and reloads so the count and the report move together', async () => {
    const calls: any[] = [];
    vi.stubGlobal('fetch', vi.fn((url: string, o?: RequestInit) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, { id: 1, role: 'admin', branch_id: 1 }));
      if (url.includes('/api/catalog/vat-treatment')) {
        calls.push({ url, method: o?.method || 'GET', body: o?.body });
        if (o?.method === 'PATCH') return Promise.resolve(json(200, { id: 7, tax_treatment: 'exempt' }));
        return Promise.resolve(json(200, DATA));
      }
      return Promise.resolve(json(200, {}));
    }));
    const { findByTestId, findAllByRole } = render(<AppProvider><VatTreatmentPanel /></AppProvider>);
    const row = await findByTestId('vat-row-7');
    fireEvent.change(row.querySelectorAll('select')[0], { target: { value: 'exempt' } });
    const save = await waitFor(() => {
      const b = Array.from(row.querySelectorAll('button')).find((x) => x.textContent === 'حفظ');
      expect(b).toBeTruthy();
      return b as HTMLButtonElement;
    });
    fireEvent.click(save);
    await waitFor(() => expect(calls.some((c) => c.method === 'PATCH')).toBe(true));
    const patch = calls.find((c) => c.method === 'PATCH');
    expect(patch.url).toContain('/api/catalog/vat-treatment/7');
    expect(JSON.parse(patch.body)).toEqual({ treatment: 'exempt', reason_code: 'vat_exempt_medicine', note: '' });
    await waitFor(() => expect(calls.filter((c) => c.method === 'GET').length).toBeGreaterThan(1));
    expect((await findAllByRole('table')).length).toBe(1);
  });

  it('offers only the reasons that belong to the chosen treatment', async () => {
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, { id: 1, role: 'admin', branch_id: 1 }));
      if (url.includes('/api/catalog/vat-treatment')) return Promise.resolve(json(200, DATA));
      return Promise.resolve(json(200, {}));
    }));
    const { findByTestId } = render(<AppProvider><VatTreatmentPanel /></AppProvider>);
    const row = await findByTestId('vat-row-7');
    const selects = row.querySelectorAll('select');
    expect(selects[0].value).toBe('shop');
    expect(Array.from(selects[1].options).map((o) => o.value)).toEqual(['shop_default']);
    fireEvent.change(selects[0], { target: { value: 'exempt' } });
    await waitFor(() => expect(Array.from(row.querySelectorAll('select')[1].options).map((o) => o.value)).toEqual(['vat_exempt_medicine', 'owner_manual']));
    fireEvent.change(row.querySelectorAll('select')[0], { target: { value: 'shop' } });
    await waitFor(() => expect(Array.from(row.querySelectorAll('select')[1].options).map((o) => o.value)).toEqual(['shop_default']));
  });
});
