import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { CatalogImportPage } from '@/modules/catalog/pages/CatalogImportPage';
import { json } from '@/test/helpers';

const user = (role: string) => ({ id: 1, username: role, full_name_en: 'Owner', full_name_ar: 'المدير', role, branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' });
const SHA = 'a'.repeat(64);

const REPORT = {
  kind: 'catalog',
  file_sha256: SHA,
  file_type: 'csv',
  rows_in_file: 4,
  columns_used: ['barcode', 'name_en'],
  columns_ignored: ['colour'],
  options: {},
  counts: { error: 1, conflict: 1, update: 1, create: 1, unchanged: 0, held: 1 },
  warnings: 1,
  stats: {},
  run_id: null,
  items_total: 5,
  items_truncated: false,
  items: [
    { action: 'error', lines: [3], label: 'Bad row', issues: [{ code: 'bad_gtin', field: 'gtin', message: 'GTIN 123 has a wrong check digit.', level: 'error' }] },
    { action: 'conflict', lines: [4, 5], label: 'Panadol 500', issues: [], reason: 'Rows 4 and 5 disagree on the strength.' },
    { action: 'held', lines: [6], label: 'Brufen', issues: [{ code: 'large_price_change', field: 'official_price', message: 'x', level: 'warning' }], held_price: 'Official price 10 to 40 (+300%) is held.' },
    { action: 'update', lines: [7], label: 'Aspirin', issues: [], matched_by: 'gtin', changes: { strength: ['', '100 mg'] }, price: { old_official: '10.00', new_official: '12.00', old_selling: '10.00', new_selling: '12.00', change_pct: '20', selling_rule: 'follows' } },
    { action: 'create', lines: [8], label: 'Cataflam', issues: [] },
  ],
};
const APPLIED = { ...REPORT, run_id: 7, stats: { created: 1, updated: 1, official_prices: 2, selling_prices: 1, batches_capped: 0 } };

type Call = { url: string; method: string; body?: FormData };

function setup(role: string, handlers: { preview?: () => Response; apply?: () => Response } = {}) {
  const calls: Call[] = [];
  vi.stubGlobal('confirm', () => true);
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, o?: RequestInit) => {
      const method = (o?.method || 'GET').toUpperCase();
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user(role)));
      if (url.includes('/api/catalog/import/')) calls.push({ url, method, body: o?.body as FormData });
      if (url.includes('/preview')) return Promise.resolve(handlers.preview ? handlers.preview() : json(200, REPORT));
      if (url.includes('/apply')) return Promise.resolve(handlers.apply ? handlers.apply() : json(200, APPLIED));
      if (url.includes('/import/runs')) return Promise.resolve(json(200, []));
      return Promise.resolve(json(200, []));
    }),
  );
  return calls;
}

const csv = (name = 'prices.csv') => new File(['barcode,name_en\n1,A\n'], name, { type: 'text/csv' });

async function pick(file: File) {
  const input = await waitFor(() => {
    const el = document.querySelector('input[type="file"]') as HTMLInputElement | null;
    expect(el).toBeTruthy();
    return el!;
  });
  fireEvent.change(input, { target: { files: [file] } });
}

describe('CatalogImportPage', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'en');
    localStorage.setItem('pharmacore_token', 'tok');
  });

  it('is closed to roles that may not import', async () => {
    const calls = setup('assistant');
    render(<AppProvider><CatalogImportPage /></AppProvider>);
    expect(await screen.findByRole('alert')).toHaveTextContent(/owner and the pharmacist/i);
    expect(document.querySelector('input[type="file"]')).toBeNull();
    expect(calls).toHaveLength(0);
  });

  it('previews a file: sends the options, lists problems first, writes nothing', async () => {
    const calls = setup('admin');
    const u = userEvent.setup();
    render(<AppProvider><CatalogImportPage /></AppProvider>);
    await pick(csv());
    await u.click(screen.getByLabelText(/Allow large price changes/i));
    await u.click(screen.getByRole('button', { name: 'Preview' }));

    const panel = await screen.findByTestId('import-preview');
    expect(calls).toHaveLength(1);
    expect(calls[0].url).toContain('/api/catalog/import/catalog/preview');
    expect(calls[0].body!.get('allow_large_price_changes')).toBe('true');
    expect(calls[0].body!.get('overwrite')).toBe('false');
    expect((calls[0].body!.get('file') as File).name).toBe('prices.csv');

    const rows = within(panel).getAllByRole('row').slice(1);
    expect(rows[0]).toHaveTextContent('Bad row'); // problems before updates
    expect(rows[0]).toHaveTextContent('GTIN check digit is wrong');
    expect(panel).toHaveTextContent('Official price 10 to 40 (+300%) is held.'); // a held price says why
    expect(panel).toHaveTextContent('Price changes held above the limit: 1'); // and the page says how to release it
    expect(panel).toHaveTextContent('colour'); // ignored column is reported
    expect(panel).not.toHaveTextContent('Cataflam'); // "needs attention" is the default view
    await u.click(within(panel).getByRole('button', { name: /All rows/ }));
    expect(panel).toHaveTextContent('Cataflam');
    expect(panel).toHaveTextContent('Aspirin');
    expect(panel).toHaveTextContent('Strength');
  });

  it('applies only after confirmation, with the preview hash and the note', async () => {
    const calls = setup('pharmacist');
    const u = userEvent.setup();
    render(<AppProvider><CatalogImportPage /></AppProvider>);
    await pick(csv('eda.csv'));
    await u.click(screen.getByRole('button', { name: 'Preview' }));
    await screen.findByTestId('import-preview');
    await u.type(screen.getByPlaceholderText(/EDA price list/), 'EDA Nov');

    await u.click(screen.getByRole('button', { name: /Apply import/ }));
    const dialog = await screen.findByRole('dialog');
    expect(dialog).toHaveTextContent('eda.csv');
    expect(calls.filter((c) => c.url.includes('/apply'))).toHaveLength(0); // nothing sent before the second click

    await u.click(within(dialog).getByRole('button', { name: 'Apply now' }));
    const done = await screen.findByTestId('import-done');
    expect(done).toHaveTextContent('#7');
    const apply = calls.filter((c) => c.url.includes('/apply'));
    expect(apply).toHaveLength(1);
    expect(apply[0].body!.get('expected_sha256')).toBe(SHA);
    expect(apply[0].body!.get('source_label')).toBe('EDA Nov');
    expect(screen.queryByTestId('import-preview')).toBeNull();
  });

  it('a double click on Apply now sends one request', async () => {
    const calls = setup('admin');
    const u = userEvent.setup();
    render(<AppProvider><CatalogImportPage /></AppProvider>);
    await pick(csv());
    await u.click(screen.getByRole('button', { name: 'Preview' }));
    await screen.findByTestId('import-preview');
    await u.click(screen.getByRole('button', { name: /Apply import/ }));
    const btn = within(await screen.findByRole('dialog')).getByRole('button', { name: 'Apply now' });
    fireEvent.click(btn);
    fireEvent.click(btn);
    await screen.findByTestId('import-done');
    expect(calls.filter((c) => c.url.includes('/apply'))).toHaveLength(1);
  });

  it('changing an option makes the preview stale, so apply is gone until previewed again', async () => {
    setup('admin');
    const u = userEvent.setup();
    render(<AppProvider><CatalogImportPage /></AppProvider>);
    await pick(csv());
    await u.click(screen.getByRole('button', { name: 'Preview' }));
    await screen.findByTestId('import-preview');
    await u.click(screen.getByLabelText(/Replace existing values/i));
    expect(screen.queryByTestId('import-preview')).toBeNull();
    expect(screen.queryByRole('button', { name: /Apply import/ })).toBeNull();
  });

  it('a refused apply (file changed) shows the server message and clears the preview', async () => {
    setup('admin', { apply: () => json(409, { detail: { code: 'file_changed', message: 'This is not the file that was previewed. Preview it again, then apply.' } }) });
    const u = userEvent.setup();
    render(<AppProvider><CatalogImportPage /></AppProvider>);
    await pick(csv());
    await u.click(screen.getByRole('button', { name: 'Preview' }));
    await screen.findByTestId('import-preview');
    await u.click(screen.getByRole('button', { name: /Apply import/ }));
    await u.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Apply now' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('not the file that was previewed');
    expect(screen.queryByTestId('import-preview')).toBeNull();
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('shows the server message when the file cannot be read', async () => {
    setup('admin', { preview: () => json(400, { detail: { code: 'bad_file', message: 'No header row found.' } }) });
    const u = userEvent.setup();
    render(<AppProvider><CatalogImportPage /></AppProvider>);
    await pick(csv());
    await u.click(screen.getByRole('button', { name: 'Preview' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('No header row found.');
  });

  it('rejects an old .xls file without calling the server', async () => {
    const calls = setup('admin');
    render(<AppProvider><CatalogImportPage /></AppProvider>);
    await pick(csv('old.xls'));
    expect(await screen.findByRole('alert')).toHaveTextContent(/\.xlsx or CSV/);
    expect(screen.getByRole('button', { name: 'Preview' })).toBeDisabled();
    expect(calls).toHaveLength(0);
  });

  it('a price list hides the catalog-only options and posts to the price-list endpoint', async () => {
    const calls = setup('admin');
    const u = userEvent.setup();
    render(<AppProvider><CatalogImportPage /></AppProvider>);
    await screen.findByLabelText(/Replace existing values/i);
    await u.click(screen.getByRole('button', { name: /Official price list/ }));
    expect(screen.queryByLabelText(/Replace existing values/i)).toBeNull();
    await pick(csv());
    await u.click(screen.getByRole('button', { name: 'Preview' }));
    await screen.findByTestId('import-preview');
    expect(calls[0].url).toContain('/api/catalog/import/price-list/preview');
  });

  it('Arabic: the screen is right-to-left and fully translated', async () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    setup('admin');
    const u = userEvent.setup();
    render(<AppProvider><CatalogImportPage onBack={() => {}} /></AppProvider>);
    await screen.findByText('استيراد الكتالوج وأسعار الجمهور');
    expect(document.documentElement.dir).toBe('rtl');
    await pick(csv());
    await u.click(screen.getByRole('button', { name: 'معاينة' }));
    const panel = await screen.findByTestId('import-preview');
    expect(panel).toHaveTextContent('رقم GTIN غير صحيح');
    expect(panel).toHaveTextContent('محتاج انتباه');
    expect(screen.queryByText('Preview')).toBeNull();
  });

  it('opening stock: shows the column hint, sends add_stock_to_existing, shows units and the missing-expiry row', async () => {
    const stockReport = {
      ...REPORT,
      items: [
        { action: 'error', lines: [3], label: 'No expiry', issues: [{ code: 'missing_expiry', field: 'expiry_date', message: 'quantity needs an expiry date', level: 'error' }] },
        { action: 'create', lines: [2], label: 'Cetamol', issues: [], opening_stock: { units: 60, lots: 1 } },
      ],
      items_total: 2,
    };
    const calls = setup('admin', { preview: () => json(200, stockReport) });
    const u = userEvent.setup();
    render(<AppProvider><CatalogImportPage /></AppProvider>);
    expect(await screen.findByTestId('opening-stock-hint')).toHaveTextContent(/quantity, expiry_date/);
    await u.click(screen.getByLabelText(/Add stock to medicines that already exist/i));
    await pick(csv());
    await u.click(screen.getByRole('button', { name: 'Preview' }));
    const panel = await screen.findByTestId('import-preview');
    expect(calls[0].body!.get('add_stock_to_existing')).toBe('true');
    expect(panel).toHaveTextContent('Quantity without an expiry date');
    await u.click(within(panel).getByRole('button', { name: /All rows/ }));
    expect(screen.getByTestId('opening-stock-line')).toHaveTextContent('Opening stock: 60 units in 1 batch(es)');
  });

  it('opening stock in Arabic: hint and row messages are translated', async () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    setup('admin', { preview: () => json(200, { ...REPORT, items: [{ action: 'error', lines: [3], label: 'x', issues: [{ code: 'missing_expiry', field: 'expiry_date', message: 'm', level: 'error' }] }], items_total: 1 }) });
    const u = userEvent.setup();
    render(<AppProvider><CatalogImportPage onBack={() => {}} /></AppProvider>);
    expect(await screen.findByTestId('opening-stock-hint')).toHaveTextContent('رصيد أول المدة');
    await pick(csv());
    await u.click(screen.getByRole('button', { name: 'معاينة' }));
    expect(await screen.findByTestId('import-preview')).toHaveTextContent('كمية من غير تاريخ صلاحية');
  });

  it('a file that was already applied needs an explicit tick before Apply, and sends confirm_duplicate', async () => {
    const dup = { ...REPORT, already_applied: { run_id: 7, applied_at: '2026-12-01T12:00:00', username: 'admin' } };
    const calls = setup('admin', { preview: () => json(200, dup) });
    const u = userEvent.setup();
    render(<AppProvider><CatalogImportPage /></AppProvider>);
    await pick(csv());
    await u.click(screen.getByRole('button', { name: 'Preview' }));
    await screen.findByTestId('import-preview');
    await u.click(screen.getByRole('button', { name: /Apply import/ }));
    expect(await screen.findByTestId('duplicate-file-warning')).toHaveTextContent('already applied');
    const apply = within(await screen.findByRole('dialog')).getByRole('button', { name: 'Apply now' });
    expect(apply).toBeDisabled();
    await u.click(within(screen.getByTestId('duplicate-file-warning')).getByRole('checkbox'));
    expect(apply).toBeEnabled();
    await u.click(apply);
    await waitFor(() => expect(calls.some((c) => c.url.includes('/apply'))).toBe(true));
    expect(calls.find((c) => c.url.includes('/apply'))!.body!.get('confirm_duplicate')).toBe('true');
  });
});
