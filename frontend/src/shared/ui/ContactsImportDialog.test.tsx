import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { ContactsImportDialog } from '@/shared/ui/ContactsImportDialog';
import { json } from '@/test/helpers';

const user = (role: string) => ({ id: 1, username: role, full_name_en: 'Owner', full_name_ar: 'المدير', role, branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' });
const SHA = 'b'.repeat(64);

const REPORT = {
  kind: 'customers',
  file_sha256: SHA,
  rows_in_file: 3,
  columns_used: ['name_en', 'phone'],
  columns_ignored: ['favourite_colour'],
  counts: { create: 2, existing: 1, error: 1 },
  run_id: null,
  items_total: 4,
  items_truncated: false,
  items: [
    { line: 2, action: 'error', name: '', message_en: 'A customer needs a phone number.', message_ar: 'العميل يحتاج رقم هاتف.' },
    { line: 3, action: 'existing', name: 'Old Customer', message_en: 'Phone 010 exists; left untouched.', message_ar: 'موجود' },
    { line: 4, action: 'create', name: 'New One', message_en: '', message_ar: '' },
    { line: 5, action: 'create', name: 'New Two', message_en: '', message_ar: '' },
  ],
};
const APPLIED = { ...REPORT, run_id: 9 };

function setup(handlers: { preview?: () => Response; apply?: () => Response } = {}) {
  const calls: { url: string; method: string }[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, o?: RequestInit) => {
      const method = (o?.method || 'GET').toUpperCase();
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user('admin')));
      if (url.includes('/api/contacts/import/')) calls.push({ url, method });
      if (url.includes('/preview')) return Promise.resolve(handlers.preview ? handlers.preview() : json(200, REPORT));
      if (url.includes('/apply')) return Promise.resolve(handlers.apply ? handlers.apply() : json(200, APPLIED));
      return Promise.resolve(json(200, []));
    })
  );
  return calls;
}

function pickFile(name = 'contacts.csv') {
  const input = screen.getByTestId('contacts-import-file') as HTMLInputElement;
  fireEvent.change(input, { target: { files: [new File(['name,phone'], name, { type: 'text/csv' })] } });
}

describe('ContactsImportDialog', () => {
  beforeEach(() => vi.restoreAllMocks());

  it('previews, confirms and applies the same file', async () => {
    const calls = setup();
    const onApplied = vi.fn();
    render(<AppProvider><ContactsImportDialog kind="customers" onClose={() => {}} onApplied={onApplied} /></AppProvider>);
    await waitFor(() => expect(screen.getByText('Import customers')).toBeTruthy());
    pickFile();
    fireEvent.click(screen.getByText('Preview'));
    await waitFor(() => expect(screen.getByTestId('contacts-import-preview')).toBeTruthy());
    expect(screen.getByText('A customer needs a phone number.')).toBeTruthy();
    expect(screen.getByText(/favourite_colour/)).toBeTruthy();
    fireEvent.click(screen.getByTestId('contacts-import-apply'));
    fireEvent.click(await screen.findByTestId('contacts-import-confirm-apply'));
    // the dialog stays open on the done state (run id + counts) until the user closes it
    await waitFor(() => expect(screen.getByTestId('contacts-import-done')).toBeTruthy());
    expect(screen.getByText(/Run #9/)).toBeTruthy();
    expect(onApplied).not.toHaveBeenCalled();
    fireEvent.click(screen.getByLabelText('Close'));
    expect(onApplied).toHaveBeenCalledTimes(1);
    expect(calls.map((c) => c.url)).toEqual([
      expect.stringContaining('/api/contacts/import/customers/preview'),
      expect.stringContaining('/api/contacts/import/customers/apply'),
    ]);
  });

  it('rejects an unsupported file before any request', async () => {
    const calls = setup();
    render(<AppProvider><ContactsImportDialog kind="suppliers" onClose={() => {}} onApplied={() => {}} /></AppProvider>);
    await waitFor(() => expect(screen.getByText('Import suppliers')).toBeTruthy());
    pickFile('notes.docx');
    expect(calls).toEqual([]);
    expect(screen.queryByText('Preview')).toBeNull();
  });

  it('a new file choice invalidates the old preview', async () => {
    setup();
    render(<AppProvider><ContactsImportDialog kind="customers" onClose={() => {}} onApplied={() => {}} /></AppProvider>);
    await waitFor(() => expect(screen.getByText('Import customers')).toBeTruthy());
    pickFile();
    fireEvent.click(screen.getByText('Preview'));
    await waitFor(() => expect(screen.getByTestId('contacts-import-preview')).toBeTruthy());
    pickFile('other.csv');
    expect(screen.queryByTestId('contacts-import-preview')).toBeNull();
  });

  it('shows nothing to apply when every row exists or errors', async () => {
    setup({ preview: () => json(200, { ...REPORT, counts: { create: 0, existing: 2, error: 1 } }) });
    render(<AppProvider><ContactsImportDialog kind="customers" onClose={() => {}} onApplied={() => {}} /></AppProvider>);
    await waitFor(() => expect(screen.getByText('Import customers')).toBeTruthy());
    pickFile();
    fireEvent.click(screen.getByText('Preview'));
    await waitFor(() => expect(screen.getByTestId('contacts-import-preview')).toBeTruthy());
    expect(screen.getByText(/Nothing to apply/)).toBeTruthy();
    expect(screen.queryByTestId('contacts-import-apply')).toBeNull();
  });
});
