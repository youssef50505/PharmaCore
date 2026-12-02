import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { BarcodeStudioPage } from '@/modules/catalog/pages/BarcodeStudioPage';
import { json } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: {} };
const MED = { id: 3, name_en: 'Panadol', name_ar: 'بنادول', barcode: '6221234567890', selling_price: 25, available_quantity: 12, nearest_expiry: '2027-03-15', nearest_batch_number: 'B1' };

function setup(medsStatus = 200, med: Record<string, unknown> = MED, list?: unknown[]) {
  localStorage.clear();
  localStorage.setItem('pharmacore_token', 'tok');
  localStorage.setItem('pharmacore_lang', 'ar');
  const fetchMock = vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (url.includes('/api/medicines/barcode/')) return Promise.resolve(url.endsWith('/6221234567890') ? json(200, med) : json(404, { detail: 'No medicine found matching this barcode.' }));
    if (url.includes('/api/medicines')) return Promise.resolve(json(medsStatus, medsStatus === 200 ? (list ?? [med]) : { detail: 'Medicines are unavailable' }));
    return Promise.resolve(json(200, []));
  });
  vi.stubGlobal('fetch', fetchMock);
  render(<AppProvider><BarcodeStudioPage /></AppProvider>);
  return fetchMock;
}

// The picker searches the server (debounced); pick the بنادول result to select a medicine.
async function searchAndPick(user: ReturnType<typeof userEvent.setup>) {
  const picker = await screen.findByPlaceholderText(/ابحث بالاسم أو الكود/);
  await user.type(picker, 'pan');
  const result = await screen.findByRole('button', { name: /بنادول/ });
  await user.click(result);
}

describe('BarcodeStudioPage', () => {
  beforeEach(() => {
    vi.unstubAllGlobals();
    // jsdom has no canvas: JsBarcode measures its caption text through a 2D context
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockImplementation((() => ({ font: '', measureText: () => ({ width: 10 }) })) as any);
  });

  it('does not load the medicine catalogue on mount', async () => {
    const fetchMock = setup();
    // Mount settles (auth/me resolves); the page must not touch the medicines list endpoint by itself.
    await screen.findByPlaceholderText(/ابحث بالاسم أو الكود/);
    await waitFor(() => expect(fetchMock).toHaveBeenCalled(), { timeout: 1000 });
    expect(fetchMock.mock.calls.map((c) => String(c[0])).filter((u) => u.includes('/api/medicines'))).toEqual([]);
  });

  it('searches the server with a bounded page as you type', async () => {
    const fetchMock = setup();
    const user = userEvent.setup();
    await searchAndPick(user);
    const listCalls = fetchMock.mock.calls.map((c) => String(c[0])).filter((u) => u.includes('/api/medicines?'));
    expect(listCalls.length).toBeGreaterThan(0);
    for (const url of listCalls) {
      const params = new URL(url, 'http://x').searchParams;
      expect(params.get('search')).toBe('pan');
      expect(Number(params.get('limit'))).toBeLessThanOrEqual(100);
    }
    // The picked medicine drives the barcode card.
    expect(await screen.findByText('١٢')).toBeInTheDocument();
  });

  it('draws the CODE-128 bars on every printed label, not only the digits', async () => {
    setup();
    const user = userEvent.setup();
    await searchAndPick(user);
    await screen.findByText('١٢');
    await waitFor(() => {
      const bars = Array.from(document.querySelectorAll('.print-area img')) as HTMLImageElement[];
      expect(bars).toHaveLength(6);
      for (const img of bars) expect(img.getAttribute('src')).toMatch(/^data:image\/svg\+xml/);
    });
  });

  it('shows the quantity and expiry in Arabic digits', async () => {
    setup();
    const user = userEvent.setup();
    await searchAndPick(user);
    expect(await screen.findByText('١٢')).toBeInTheDocument();
    expect(screen.getAllByText(/٢٠٢٧/).length).toBeGreaterThan(0);
  });

  it('keeps the label sheet valid when the copies field is cleared', async () => {
    setup();
    const user = userEvent.setup();
    await searchAndPick(user);
    const copies = await screen.findByLabelText('عدد الملصقات');
    await user.clear(copies);
    expect(document.querySelectorAll('.print-area > div')).toHaveLength(1);
  });

  it('tells the user when the medicine search fails', async () => {
    setup(500);
    const user = userEvent.setup();
    const picker = await screen.findByPlaceholderText(/ابحث بالاسم أو الكود/);
    await user.type(picker, 'pan');
    expect(await screen.findByText(/Medicines are unavailable/)).toBeInTheDocument();
  });

  it('writes the label expiry in Arabic digits in the Arabic UI', async () => {
    setup();
    const user = userEvent.setup();
    await searchAndPick(user);
    await screen.findByLabelText('عدد الملصقات');
    const labels = Array.from(document.querySelectorAll('.print-area > div'));
    expect(labels.length).toBeGreaterThan(0);
    for (const label of labels) {
      expect(label.textContent).not.toMatch(/2027|27-03/);
      expect(label.textContent).toMatch(/٢٠٢٧|٢٧/);
    }
  });

  it('finds the medicine when a 2D GS1 pack code is scanned', async () => {
    setup(200, { ...MED, id: 4, name_en: 'Scanned', name_ar: 'ممسوح' }, [MED]);
    const user = userEvent.setup();
    await searchAndPick(user);
    await screen.findByLabelText('عدد الملصقات');
    await user.type(screen.getByPlaceholderText(/امسح/), '(01)06221234567890(17)270331(10)B1{Enter}');
    expect(await screen.findByRole('heading', { name: 'ممسوح' })).toBeInTheDocument();
  });

  it('guides the user when a search matches no medicines', async () => {
    setup(200, MED, []);
    const user = userEvent.setup();
    const picker = await screen.findByPlaceholderText(/ابحث بالاسم أو الكود/);
    await user.type(picker, 'pan');
    expect(await screen.findByText(/لا توجد نتائج مطابقة/)).toBeInTheDocument();
  });

  it('never shows an English-only error in the Arabic UI when the search fails', async () => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'ar');
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (url.includes('/api/medicines')) return Promise.reject(new Error());
      return Promise.resolve(json(200, []));
    }));
    render(<AppProvider><BarcodeStudioPage /></AppProvider>);
    const user = userEvent.setup();
    const picker = await screen.findByPlaceholderText(/ابحث بالاسم أو الكود/);
    await user.type(picker, 'pan');
    // network-down path: the shared client already speaks Arabic; the page's own last-resort fallback does too
    expect(await screen.findByText(/مشكلة في الاتصال بالسيرفر|تعذر البحث عن الأدوية/)).toBeInTheDocument();
    expect(screen.queryByText(/Could not search medicines/)).not.toBeInTheDocument();
  });

  it('does not look anything up when Enter is pressed in the picker with an empty scan field', async () => {
    const fetchMock = setup();
    const user = userEvent.setup();
    const picker = await screen.findByPlaceholderText(/ابحث بالاسم أو الكود/);
    await user.type(picker, 'pan');
    await screen.findByRole('button', { name: /بنادول/ });
    await user.type(picker, '{Enter}');
    const lookupCalls = fetchMock.mock.calls.map((c) => String(c[0])).filter((u) => u.includes('/api/medicines/barcode/'));
    expect(lookupCalls).toEqual([]);
    expect(screen.queryByText(/No medicine found/)).not.toBeInTheDocument();
  });

  it('warns when the EAN-13 check digit is wrong', async () => {
    setup();
    await searchAndPick(userEvent.setup());
    expect(await screen.findByRole('alert')).toHaveTextContent('رقم التحقق');
  });

  it('shows no check-digit warning for a valid EAN-13', async () => {
    setup(200, MED, [{ ...MED, barcode: '6221234567891' }]);
    await searchAndPick(userEvent.setup());
    await screen.findByLabelText('عدد الملصقات');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('isolates each subtitle segment so Latin runs do not reorder in Arabic', async () => {
    setup(200, MED, [{ ...MED, active_ingredient: 'Paracetamol', strength: '500 mg', dosage_form: 'Tablet' }]);
    await searchAndPick(userEvent.setup());
    const sub = await screen.findByTestId('medicine-subtitle');
    expect(sub.querySelectorAll('bdi')).toHaveLength(3);
  });

  it('draws a barcode saved with Arabic-Indic digits in Western digits', async () => {
    setup(200, { ...MED, barcode: '٦٢٢١٢٣٤٥٦٧٨٩٠' });
    const user = userEvent.setup();
    await searchAndPick(user);
    await screen.findByText('١٢');
    await waitFor(() => expect(document.querySelector('svg.max-w-full text')?.textContent).toBe('6221234567890'));
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('says so instead of showing a blank panel when the barcode cannot be encoded', async () => {
    setup(200, { ...MED, barcode: 'باركود' });
    const user = userEvent.setup();
    await searchAndPick(user);
    expect(await screen.findByRole('alert')).toHaveTextContent('تعذر رسم الباركود');
  });

  it('accepts Arabic-Indic digits in the copies field', async () => {
    setup();
    const user = userEvent.setup();
    await searchAndPick(user);
    const copies = await screen.findByLabelText('عدد الملصقات');
    await user.clear(copies);
    await user.type(copies, '٨');
    await waitFor(() => expect(document.querySelectorAll('.print-area > div')).toHaveLength(8));
  });

  it('looks up a barcode typed with Arabic-Indic digits', async () => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'ar');
    const calls: string[] = [];
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      calls.push(String(url));
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (url.includes('/api/medicines/barcode/')) return Promise.resolve(json(200, MED));
      if (url.includes('/api/medicines')) return Promise.resolve(json(200, [MED]));
      return Promise.resolve(json(200, []));
    }));
    render(<AppProvider><BarcodeStudioPage /></AppProvider>);
    const user = userEvent.setup();
    const scan = await screen.findByPlaceholderText(/امسح أو اكتب الباركود/);
    await user.type(scan, '٦٢٢١٢٣٤٥٦٧٨٩٠{enter}');
    await screen.findByText(/تم العثور على/);
    expect(calls.some((u) => u.includes('/api/medicines/barcode/6221234567890'))).toBe(true);
  });
});
