import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { ContactsImportDialog } from '@/shared/ui/ContactsImportDialog';
import { json } from '@/test/helpers';

/** The importer repairs what Excel broke (a mobile that lost its leading zero) and says so on the row.
 *  The preview table used to print only «هيتحفظ» for a create row, so the pharmacist was never told the
 *  number in the file was changed before it was written. */
const user = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };

const REPORT = {
  kind: 'customers',
  file_sha256: 'b'.repeat(64),
  rows_in_file: 2,
  columns_used: ['name_en', 'phone'],
  columns_ignored: [],
  counts: { create: 2, existing: 0, error: 0 },
  run_id: null,
  items_total: 2,
  items_truncated: false,
  items: [
    {
      line: 3, action: 'create', name: 'Karim',
      message_en: 'The number had no leading zero (Excel drops it); it is saved as 01011122233.',
      message_ar: 'الرقم كان ناقص الصفر (إكسل بيرميه)؛ هيتحفظ 01011122233.',
    },
    { line: 4, action: 'create', name: 'Salma', message_en: '', message_ar: '' },
  ],
};

function setup() {
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
    if (url.includes('/preview')) return Promise.resolve(json(200, REPORT));
    return Promise.resolve(json(200, []));
  }));
}

async function openPreview() {
  render(<AppProvider><ContactsImportDialog kind="customers" onClose={() => {}} onApplied={() => {}} /></AppProvider>);
  await waitFor(() => expect(screen.getByTestId('contacts-import-dialog')).toBeTruthy());
  const input = screen.getByTestId('contacts-import-file') as HTMLInputElement;
  fireEvent.change(input, { target: { files: [new File(['name,phone'], 'old-system.xlsx', { type: 'text/csv' })] } });
  fireEvent.click(screen.getByText(/Preview|معاينة/));
  await waitFor(() => expect(screen.getByTestId('contacts-import-preview')).toBeTruthy());
}

describe('ContactsImportDialog row notes', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    localStorage.clear();
  });

  it('shows the note the importer returned for a row it will create', async () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    setup();
    await openPreview();
    expect(screen.getByText(/الرقم كان ناقص الصفر/)).toBeTruthy();
    expect(screen.getByText(/01011122233/)).toBeTruthy();
  });

  it('leaves a plain row alone', async () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    setup();
    await openPreview();
    const cells = screen.getAllByText('هيتحفظ');
    expect(cells.length).toBe(2);
    // only the repaired row carries extra text next to its result
    expect(screen.getAllByText(/الصفر/).length).toBe(1);
  });
});
