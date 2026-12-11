import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { SetupWizard } from '@/modules/dashboard/components/SetupWizard';
import { json } from '@/test/helpers';

const BACKUPS = [
  { filename: 'pharmacore_backup_20261120_220000.db', size_kb: 512.5, created_at: '2026-11-20T22:00:00' },
];

function setup(handlers: { upload?: () => Response; restore?: () => Response } = {}) {
  localStorage.setItem('pharmacore_lang', 'ar');
  sessionStorage.setItem('pharmacore_setup_code', 'test-setup-code');  // the first-run screens ask for it (#1975)
  const calls: { url: string; method: string; body?: any }[] = [];
  const user = { id: 1, username: 'owner', role: 'admin', full_name_ar: 'أحمد', full_name_en: 'Ahmed', branch_id: 1, permissions: { pages: [] } };
  vi.stubGlobal('fetch', vi.fn((url: string, opts?: any) => {
    const method = (opts?.method || 'GET').toUpperCase();
    if (url.includes('/api/setup/restore-upload')) { calls.push({ url, method }); return Promise.resolve(handlers.upload ? handlers.upload() : json(200, { filename: 'first_run_upload_x.db', tables: ['users', 'medicines'], counts: { users: 3, medicines: 120 } })); }
    if (url.includes('/api/setup/restore/')) { calls.push({ url, method, body: JSON.parse(opts.body) }); return Promise.resolve(handlers.restore ? handlers.restore() : json(200, { status: 'restored' })); }
    if (url.includes('/api/setup/backups')) return Promise.resolve(json(200, BACKUPS));
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
    if (url.includes('/api/sessions')) return Promise.resolve(json(200, { session: null }));
    return Promise.resolve(json(200, {}));
  }));
  render(<AppProvider><SetupWizard /></AppProvider>);
  return calls;
}

async function openRestore() {
  fireEvent.click(await screen.findByTestId('first-run-open-restore'));
  await screen.findByTestId('first-run-restore');
}

describe('FirstRunRestore (Arabic)', () => {
  it('lists machine backups and restores one after typing the exact filename', async () => {
    const calls = setup();
    await openRestore();
    await screen.findByText('pharmacore_backup_20261120_220000.db');
    fireEvent.click(screen.getByTestId('first-run-restore-pharmacore_backup_20261120_220000.db'));
    const input = await screen.findByTestId('first-run-confirm-input');
    // wrong text keeps the button disabled
    fireEvent.change(input, { target: { value: 'nope' } });
    expect((screen.getByTestId('first-run-confirm-go') as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(input, { target: { value: 'pharmacore_backup_20261120_220000.db' } });
    fireEvent.click(screen.getByTestId('first-run-confirm-go'));
    await screen.findByTestId('first-run-restore-done');
    const restoreCall = calls.find((c) => c.url.includes('/api/setup/restore/'));
    expect(restoreCall?.method).toBe('POST');
    expect(restoreCall?.body).toEqual({ confirm: 'pharmacore_backup_20261120_220000.db' });
  });

  it('uploads a backup, shows the inspection summary, and restores it', async () => {
    const calls = setup();
    await openRestore();
    fireEvent.change(screen.getByTestId('first-run-upload'), { target: { files: [new File(['x'], 'old.db')] } });
    await screen.findByTestId('first-run-upload-report');
    expect(screen.getByText(/مستخدم/)).toBeTruthy();
    fireEvent.click(screen.getByTestId('first-run-restore-uploaded'));
    fireEvent.change(await screen.findByTestId('first-run-confirm-input'), { target: { value: 'first_run_upload_x.db' } });
    fireEvent.click(screen.getByTestId('first-run-confirm-go'));
    await screen.findByTestId('first-run-restore-done');
    expect(calls.some((c) => c.url.includes('/api/setup/restore-upload'))).toBe(true);
  });

  it('shows the server error when the upload is refused', async () => {
    setup({ upload: () => json(400, { detail: 'unsupported_backup: Upload a PharmaCore backup file (.db or .dump, optionally encrypted .enc).', code: 'unsupported_backup' }) });
    await openRestore();
    fireEvent.change(screen.getByTestId('first-run-upload'), { target: { files: [new File(['x'], 'notes.txt')] } });
    await waitFor(() => expect(screen.getByText(/unsupported_backup/)).toBeTruthy());
    expect(screen.queryByTestId('first-run-upload-report')).toBeNull();
  });

  it('back returns to the wizard steps', async () => {
    setup();
    await openRestore();
    fireEvent.click(screen.getByText('رجوع للإعداد'));
    await screen.findByPlaceholderText('اسم الصيدلية بالعربي');
  });
});

describe('the restore screen reads the refusal code, not the sentence', () => {
  it('reloads into the login screen when setup is already done, whatever the server says', async () => {
    localStorage.setItem('pharmacore_lang', 'ar');
  sessionStorage.setItem('pharmacore_setup_code', 'test-setup-code');  // the first-run screens ask for it (#1975)
    const reload = vi.fn();
    const real = window.location;
    Object.defineProperty(window, 'location', { configurable: true, value: { ...real, reload } });
    const user = { id: 1, username: 'owner', role: 'admin', full_name_ar: 'أحمد', full_name_en: 'Ahmed', branch_id: 1, permissions: { pages: [] } };
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/setup/backups')) return Promise.resolve(json(409, { detail: 'Setup is already finished.', code: 'setup_already_done' }));
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
      if (url.includes('/api/sessions')) return Promise.resolve(json(200, { session: null }));
      return Promise.resolve(json(200, {}));
    }));
    render(<AppProvider><SetupWizard /></AppProvider>);
    await openRestore();
    await waitFor(() => expect(reload).toHaveBeenCalled());
    Object.defineProperty(window, 'location', { configurable: true, value: real });
  });
});
