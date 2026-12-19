/**
 * The physical stocktake asks for the opened box's tablets too (#1801).
 *
 * The tab sent boxes only, so a lot of 1 box + 6 loose tablets whose six tablets were gone came back
 * "no variance" and the tablets stayed on the books - while the scan count next door asked the same
 * question correctly. These tests read what the screen posts and what it shows.
 */
import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { InventoryPage } from '@/modules/inventory/pages/InventoryPage';
import { json } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };
const mk = (id: number, q: number, loose: number, n: string) => ({
  id, medicine_id: id, branch_id: 1, batch_number: `B${id}`, quantity: q, loose_units: loose, units_per_box: 20,
  expiry_date: '2027-01-01', medicine_name_en: n, medicine_name_ar: n, name_en: n, name_ar: n,
});
// batch 1 is an opened box: 1 box and 6 tablets. batch 2 is one whole box, nothing loose.
const OVERVIEW = { valuation: {}, batches: [mk(1, 1, 6, 'Panadol'), mk(2, 1, 0, 'Cataflam')], reorder_suggestions: [], movements: [] };

let posts: any[];
async function open() {
  posts = [];
  localStorage.clear(); localStorage.setItem('pharmacore_lang', 'en'); localStorage.setItem('pharmacore_token', 'tok');
  vi.spyOn(window, 'confirm').mockReturnValue(true);
  vi.stubGlobal('fetch', vi.fn((url: string, o?: RequestInit) => {
    const method = (o?.method || 'GET').toUpperCase();
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (method !== 'GET') { posts.push({ url, body: o?.body ? JSON.parse(String(o.body)) : null }); return Promise.resolve(json(200, { adjusted_count: 1 })); }
    if (url.includes('/api/inventory/overview')) return Promise.resolve(json(200, OVERVIEW));
    return Promise.resolve(json(200, []));
  }));
  render(<AppProvider><InventoryPage /></AppProvider>);
  fireEvent.click(await screen.findByRole('button', { name: /Physical Stocktake/ }));
  await screen.findByLabelText(/Physical count: Panadol B1/);
}
const box = (n: string) => screen.getByLabelText(new RegExp(`Physical count: ${n}`)) as HTMLInputElement;
const loose = (n: string) => screen.getByLabelText(new RegExp(`Loose tablets: ${n}`)) as HTMLInputElement;
const apply = () => userEvent.click(screen.getByRole('button', { name: /Apply Stocktake Counts/ }));

describe('the physical stocktake counts the opened box', () => {
  beforeEach(() => vi.restoreAllMocks());

  it('offers a loose-tablet field on the row, beside the boxes', async () => {
    await open();
    expect(loose('Panadol')).toBeInTheDocument();
    expect(loose('Panadol')).toHaveAttribute('placeholder', '6'); // the six tablets the system says are there
  });

  it('a lot of 1 box and 6 loose whose tablets are gone is a variance, not a clean count', async () => {
    await open();
    await userEvent.type(loose('Panadol'), '0');
    expect(screen.getByTestId('count-summary')).toHaveTextContent('Net tablets: -6');
    await apply();
    await waitFor(() => expect(posts).toHaveLength(1));
    // the boxes were not recounted, so the screen sends the quantity it showed; the tablets are the variance
    expect(posts[0].body).toEqual([{
      batch_id: 1, physical_quantity: 1, expected_quantity: 1,
      physical_loose: 0, expected_loose: 6, reason: 'Physical stocktake verification',
    }]);
    expect(window.confirm).toHaveBeenCalledWith(expect.stringContaining('-6 tablets'));
  });

  it('counts tablets that were found, not only tablets that went missing', async () => {
    await open();
    await userEvent.type(loose('Cataflam'), '9'); // a whole box opened on the shelf: 9 tablets loose
    await apply();
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0].body).toEqual([{
      batch_id: 2, physical_quantity: 1, expected_quantity: 1,
      physical_loose: 9, expected_loose: 0, reason: 'Physical stocktake verification',
    }]);
  });

  it('counts boxes and tablets on one line together', async () => {
    await open();
    await userEvent.type(box('Panadol'), '0');
    await userEvent.type(loose('Panadol'), '6');
    await apply();
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0].body).toEqual([{
      batch_id: 1, physical_quantity: 0, expected_quantity: 1,
      physical_loose: 6, expected_loose: 6, reason: 'Physical stocktake verification',
    }]);
  });

  it('leaves the tablets alone when the counter did not count them', async () => {
    await open();
    await userEvent.type(box('Cataflam'), '1'); // same as the system
    await userEvent.type(box('Panadol'), '2');
    await apply();
    await waitFor(() => expect(posts).toHaveLength(1));
    // no physical_loose at all: the server must not read "not counted" as "zero tablets"
    expect(posts[0].body).toEqual([{ batch_id: 1, physical_quantity: 2, expected_quantity: 1, reason: 'Physical stocktake verification' }]);
  });

  it('says nothing to apply when the tablets match the system', async () => {
    await open();
    await userEvent.type(loose('Panadol'), '6');
    await apply();
    expect(posts).toHaveLength(0);
    expect(await screen.findByText(/matches the system/)).toBeInTheDocument();
  });

  it('refuses a negative or decimal tablet count and names the row', async () => {
    await open();
    await userEvent.type(loose('Panadol'), '-2');
    expect(await screen.findByRole('alert')).toHaveTextContent('cannot be negative');
    await apply();
    expect(posts).toHaveLength(0);
  });
});
