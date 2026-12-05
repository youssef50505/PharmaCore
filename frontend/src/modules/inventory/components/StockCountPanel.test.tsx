import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { StockCountPanel } from '@/modules/inventory/components/StockCountPanel';
import { json } from '@/test/helpers';

const USER = { id: 1, username: 'p', full_name_en: 'P', full_name_ar: 'ص', role: 'pharmacist', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: 'a@b.c' };
const ROW = { batch_id: 1, medicine_name_en: 'Panadol', medicine_name_ar: 'بنادول', barcode: '123', batch_number: 'L1', expiry_date: '2027-01-01', counted_quantity: 3, system_quantity: 5, system_at_scan: 5, variance: -2 };
const DETAIL = { id: 7, branch_id: 1, status: 'open', note: '', created_at: '2026-11-30T10:00:00', applied_at: null, rows: [ROW], units_counted: 3, lines_with_variance: 1, variance_units: -2, uncounted_batches: 4 };

function setup(scanReply: any, detail: any = DETAIL) {
  const calls: { url: string; init?: any }[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string, init?: any) => {
    calls.push({ url, init });
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, USER));
    if (url.includes('/scan')) return Promise.resolve(json(200, scanReply));
    if (url.includes('/apply')) return Promise.resolve(json(200, { adjusted_count: 1 }));
    if (url.includes('/api/inventory/counts/7')) return Promise.resolve(json(200, detail));
    if (url.includes('/api/inventory/counts')) return Promise.resolve(json(200, { rows: [{ id: 7, branch_id: 1, status: 'open', note: 'Shelf A', created_at: '2026-11-30T10:00:00', applied_at: null }], total: 1 }));
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><StockCountPanel /></AppProvider>);
  return calls;
}

describe('StockCountPanel', () => {
  beforeEach(() => { localStorage.clear(); localStorage.setItem('pharmacore_token', 'tok'); localStorage.setItem('pharmacore_lang', 'en'); });

  it('opens a count, scans a barcode and shows the difference and the unscanned warning count', async () => {
    const calls = setup({ status: 'counted', ...ROW });
    await userEvent.click(await screen.findByRole('button', { name: 'Continue' }));
    expect(await screen.findByText('Panadol')).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText('Barcode'), '123{enter}');
    await waitFor(() => expect(calls.some((c) => c.url.includes('/counts/7/scan'))).toBe(true));
    const body = JSON.parse(calls.find((c) => c.url.includes('/scan'))!.init.body);
    expect(body).toMatchObject({ barcode: '123', quantity: 1, mode: 'add' });
    expect(screen.getAllByText('-2').length).toBeGreaterThan(0);
  });

  it('asks which lot when the server says batch_required, then rescans with that lot', async () => {
    const calls = setup({ status: 'batch_required', medicine_id: 1, medicine_name_en: 'Panadol', medicine_name_ar: 'بنادول', candidates: [{ batch_id: 1, batch_number: 'L1', expiry_date: '2027-01-01', system_quantity: 5 }, { batch_id: 2, batch_number: 'L2', expiry_date: '2027-06-01', system_quantity: 8 }] });
    await userEvent.click(await screen.findByRole('button', { name: 'Continue' }));
    await screen.findByText('Panadol');
    await userEvent.type(screen.getByLabelText('Barcode'), '123{enter}');
    const choice = await screen.findByRole('button', { name: /L2/ });
    await userEvent.click(choice);
    await waitFor(() => expect(calls.filter((c) => c.url.includes('/scan'))).toHaveLength(2));
    expect(JSON.parse(calls.filter((c) => c.url.includes('/scan'))[1].init.body)).toMatchObject({ barcode: '123', batch_number: 'L2' });
  });

  it('applies only after a confirm that mentions the batches nobody scanned', async () => {
    const calls = setup({ status: 'counted', ...ROW });
    await userEvent.click(await screen.findByRole('button', { name: 'Continue' }));
    await screen.findByText('Panadol');
    const c = vi.spyOn(window, 'confirm').mockReturnValue(false);
    await userEvent.click(screen.getByRole('button', { name: 'Apply the count' }));
    expect(c.mock.calls[0][0]).toMatch(/4 batches/);
    expect(calls.some((x) => x.url.includes('/apply'))).toBe(false);
    c.mockReturnValue(true);
    await userEvent.click(screen.getByRole('button', { name: 'Apply the count' }));
    await waitFor(() => expect(calls.some((x) => x.url.includes('/apply'))).toBe(true));
    fireEvent.click(document.body);
  });

  it('counts the tablets of an opened box beside the boxes and shows each in its own unit', async () => {
    const opened = {
      ...DETAIL, unit: 'box', loose_unit: 'tablet', units_counted_loose: 2, variance_loose_units: -3,
      rows: [{ ...ROW, counted_quantity: 0, counted_loose_quantity: 2, system_loose_units: 5, system_at_scan: 0, system_at_scan_loose: 5, variance: 0, variance_loose: -3 }],
    };
    const calls = setup({ status: 'counted', ...opened.rows[0] }, opened);
    await userEvent.click(await screen.findByRole('button', { name: 'Continue' }));
    expect(await screen.findByText('Panadol')).toBeInTheDocument();
    const tabletText = (t: string) => screen.queryAllByText((_, el) => el?.tagName === 'SPAN' && (el.textContent || '').trim() === t && el.className.includes('block'));
    expect(tabletText('2 tablets').length).toBeGreaterThan(0);   // counted, never added to the boxes
    expect(tabletText('-3 tablets').length).toBeGreaterThan(0);  // the loose variance is not reported as zero
    await userEvent.type(screen.getByLabelText('Barcode'), '123{enter}');
    const loose = screen.getByLabelText('Loose tablets (opened box)');
    await userEvent.clear(loose);
    await userEvent.type(loose, '5');
    await userEvent.type(screen.getByLabelText('Barcode'), '123{enter}');
    await waitFor(() => expect(calls.some((c) => c.url.includes('/counts/7/scan'))).toBe(true));
    const bodies = calls.filter((c) => c.url.includes('/scan')).map((c) => JSON.parse(c.init.body));
    expect(bodies[bodies.length - 1]).toMatchObject({ barcode: '123', quantity: 1, loose_quantity: 5 });
  });
});
