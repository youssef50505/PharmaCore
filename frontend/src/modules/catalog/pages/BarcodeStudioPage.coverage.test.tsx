import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { BarcodeStudioPage } from '@/modules/catalog/pages/BarcodeStudioPage';
import { json } from '@/test/helpers';

const qrPayloads: string[] = [];
vi.mock('qrcode', () => ({
  default: {
    toDataURL: vi.fn((payload: string) => {
      qrPayloads.push(payload);
      return Promise.resolve('data:image/png;base64,AAAA');
    }),
  },
}));

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: {} };
const MED = { id: 3, name_en: 'Panadol', name_ar: 'بنادول', barcode: '6221234567890', selling_price: 25, available_quantity: 12, nearest_expiry: '2027-03-15', nearest_batch_number: 'B1' };
const MED2 = { id: 4, name_en: 'Augmentin', name_ar: 'اوجمنتين', barcode: '6229990000011', selling_price: 80, available_quantity: 5, nearest_expiry: '2027-08-31', nearest_batch_number: 'B9' };

let fetchMock: ReturnType<typeof vi.fn>;

function setup() {
  localStorage.clear();
  localStorage.setItem('pharmacore_token', 'tok');
  localStorage.setItem('pharmacore_lang', 'en');
  fetchMock = vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (url.includes('/api/medicines/barcode/6229990000011')) return Promise.resolve(json(200, MED2));
    if (url.includes('/api/medicines/barcode/')) return Promise.resolve(json(404, { detail: 'No medicine found matching this barcode.', code: 'medicine_barcode_not_found' }));
    if (url.includes('/api/medicines')) return Promise.resolve(json(200, [MED, MED2]));
    return Promise.resolve(json(200, []));
  });
  vi.stubGlobal('fetch', fetchMock);
  render(<AppProvider><BarcodeStudioPage /></AppProvider>);
}

const lookupCalls = () => fetchMock.mock.calls.map((c) => String(c[0])).filter((u) => u.includes('/api/medicines/barcode/'));
const labels = () => document.querySelectorAll('.print-area > div');

// The picker searches the server (debounced); pick a result to select a medicine.
async function searchAndPick(user: ReturnType<typeof userEvent.setup>, term: string, name: RegExp) {
  const picker = await screen.findByPlaceholderText(/Search by name or code/);
  await user.type(picker, term);
  const result = await screen.findByRole('button', { name });
  await user.click(result);
}

describe('BarcodeStudioPage coverage', () => {
  beforeEach(() => {
    vi.unstubAllGlobals();
    qrPayloads.length = 0;
  });

  it('encodes the QR payload with id, barcode, name, price, nearest batch and expiry', async () => {
    setup();
    const user = userEvent.setup();
    await searchAndPick(user, 'pan', /Panadol/);
    await waitFor(() => expect(qrPayloads.length).toBeGreaterThan(0));
    expect(JSON.parse(qrPayloads[qrPayloads.length - 1])).toEqual({
      id: 3, barcode: '6221234567890', name: 'Panadol', price_egp: 25, batch: 'B1', exp: '2027-03-15',
    });
  });

  it('clamps the label copies between 1 and 24', async () => {
    setup();
    const user = userEvent.setup();
    await searchAndPick(user, 'pan', /Panadol/);
    const copies = await screen.findByLabelText('Label copies');
    fireEvent.change(copies, { target: { value: '99' } });
    expect(labels()).toHaveLength(24);
    fireEvent.change(copies, { target: { value: '-5' } });
    expect(labels()).toHaveLength(1);
    fireEvent.change(copies, { target: { value: '7' } });
    expect(labels()).toHaveLength(7);
  });

  it('prints every label barcode in an LTR-isolated box with Western digits', async () => {
    setup();
    const user = userEvent.setup();
    await searchAndPick(user, 'pan', /Panadol/);
    await screen.findByLabelText('Label copies');
    const boxes = document.querySelectorAll('.print-area [dir="ltr"]');
    expect(boxes.length).toBe(labels().length);
    boxes.forEach((b) => expect(b.textContent?.trim()).toBe('6221234567890'));
  });

  it('looks a barcode up by trimmed, URL-encoded value and switches to the match', async () => {
    setup();
    const user = userEvent.setup();
    const input = await screen.findByPlaceholderText(/Scan or enter barcode/);
    await user.type(input, '  6229990000011  {Enter}');
    await waitFor(() => expect(lookupCalls()).toHaveLength(1));
    expect(lookupCalls()[0]).toMatch(/\/api\/medicines\/barcode\/6229990000011$/);
    expect(await screen.findByText('Matched: Augmentin')).toBeInTheDocument();
    await waitFor(() => expect(JSON.parse(qrPayloads[qrPayloads.length - 1]).id).toBe(4));
  });

  it('percent-encodes characters that would break the lookup path', async () => {
    setup();
    const user = userEvent.setup();
    await user.type(await screen.findByPlaceholderText(/Scan or enter barcode/), 'a/b?c{Enter}');
    await waitFor(() => expect(lookupCalls()).toHaveLength(1));
    expect(lookupCalls()[0]).toContain('a%2Fb%3Fc');
  });

  it('shows the server message and keeps the current medicine when the barcode is unknown', async () => {
    setup();
    const user = userEvent.setup();
    await searchAndPick(user, 'pan', /Panadol/);
    await screen.findByRole('heading', { name: 'Panadol' });
    await user.type(await screen.findByPlaceholderText(/Scan or enter barcode/), '000{Enter}');
    expect(await screen.findByText(/No medicine found matching this barcode/)).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Panadol' })).toBeInTheDocument();
  });

  it('ignores a blank scan without calling the API', async () => {
    setup();
    const user = userEvent.setup();
    await user.type(await screen.findByPlaceholderText(/Scan or enter barcode/), '   {Enter}');
    expect(lookupCalls()).toHaveLength(0);
  });

  it('switches the studio to the medicine picked from the search results', async () => {
    setup();
    const user = userEvent.setup();
    await searchAndPick(user, 'aug', /Augmentin/);
    expect(await screen.findByRole('heading', { name: 'Augmentin' })).toBeInTheDocument();
    await waitFor(() => expect(JSON.parse(qrPayloads[qrPayloads.length - 1]).barcode).toBe('6229990000011'));
  });
});
