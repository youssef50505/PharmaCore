import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { SecurityBackupPage } from '@/modules/platform/pages/SecurityBackupPage';
import { json } from '@/test/helpers';

vi.mock('@/modules/platform/components/SystemHealthPanel', () => ({ default: () => null }));
vi.mock('@/modules/dashboard/components/FirstDayChecklist', () => ({ FirstDayChecklist: () => null }));

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: {} };
const BACKUP = { filename: 'pharmacore_backup_1.db', size_kb: 12, created_at: '2026-11-27T10:00:00' };

function setup(opts: { backupsStatus?: number; downloadStatus?: number; dryRunStatus?: number; dryRun?: any; restoreBody?: any } = {}) {
  localStorage.clear();
  localStorage.setItem('pharmacore_lang', 'en');
  localStorage.setItem('pharmacore_token', 'tok');
  const fn = vi.fn((url: string, init?: RequestInit) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    if (url.includes('/api/security/backups')) return Promise.resolve(json(opts.backupsStatus ?? 200, opts.backupsStatus && opts.backupsStatus !== 200 ? { detail: 'Backups are unavailable' } : [BACKUP]));
    if (url.includes('/api/security/backup/download')) return Promise.resolve(json(opts.downloadStatus ?? 200, { detail: 'Download refused' }));
    if (url.includes('/dry-run')) return Promise.resolve(json(opts.dryRunStatus ?? 200, opts.dryRunStatus && opts.dryRunStatus !== 200 ? { detail: 'Backup file is corrupted or not a valid SQLite database.' } : (opts.dryRun ?? { integrity: 'ok', tables: ['users', 'medicines', 'sales'], counts: { users: 7 } })));
    if (url.includes('/api/security/restore/')) return new Promise((r) => setTimeout(() => r(json(200, opts.restoreBody ?? {})), 50));
    if (url.includes('/api/security/audit-logs')) return Promise.resolve(json(200, []));
    return Promise.resolve(json(200, []));
  });
  vi.stubGlobal('fetch', fn);
  vi.stubGlobal('confirm', vi.fn(() => true));
  window.confirm = vi.fn(() => true);
  render(<AppProvider><SecurityBackupPage /></AppProvider>);
  return fn;
}

describe('SecurityBackupPage', () => {
  beforeEach(() => { vi.unstubAllGlobals(); });

  it('a double click on Restore sends one restore request', async () => {
    const fn = setup();
    const user = userEvent.setup();
    const btn = await screen.findByRole('button', { name: /restore/i });
    await user.dblClick(btn);
    await waitFor(() => expect(fn.mock.calls.filter((c: any[]) => String(c[0]).includes('/api/security/restore/'))).toHaveLength(1));
  });

  it('checks a backup with a dry run before any restore, and reports what it found', async () => {
    const fn = setup();
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: /^check$/i }));
    await waitFor(() => expect(fn.mock.calls.filter((c: any[]) => String(c[0]).includes('/dry-run'))).toHaveLength(1));
    expect(String(fn.mock.calls.find((c: any[]) => String(c[0]).includes('/dry-run'))![0])).toContain(encodeURIComponent('pharmacore_backup_1.db'));
    expect(await screen.findByText(/Backup is good: 3 tables, 7 users/i)).toBeInTheDocument();
  });

  it('a corrupt backup is reported by the check and no restore is attempted', async () => {
    const fn = setup({ dryRunStatus: 400 });
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: /^check$/i }));
    expect(await screen.findByText(/corrupted or not a valid SQLite database/i)).toBeInTheDocument();
    expect(fn.mock.calls.filter((c: any[]) => /\/api\/security\/restore\/[^/]+$/.test(String(c[0])))).toHaveLength(0);
  });

  it('says the copy is from an older version when the server could not upgrade it, and names the way back', async () => {
    setup({ restoreBody: { status: 'restored', schema_needs_upgrade: true, schema_upgraded: false, safety_backup: 'pre_restore_safety_1.db' } });
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: /restore/i }));
    expect(await screen.findByText(/older version and could not be upgraded automatically/i)).toBeInTheDocument();
    expect(await screen.findByText(/pre_restore_safety_1\.db/)).toBeInTheDocument();
  });

  it('shows the error when a backup download fails', async () => {
    setup({ downloadStatus: 500 });
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: /download/i }));
    expect(await screen.findByText(/Download refused/)).toBeInTheDocument();
  });

  it('renders backup and audit times with Arabic-Indic digits in AR mode', async () => {
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'ar');
    localStorage.setItem('pharmacore_token', 'tok');
    const LOG = { id: 7, created_at: '2026-11-27T10:00:00', username: 'admin', action: 'LOGIN_SUCCESS', severity: 'info', branch_id: 1, details: '', session_id: null, ip_address: '1.2.3.4' };
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (url.includes('/api/security/backups')) return Promise.resolve(json(200, [BACKUP]));
      if (url.includes('/api/security/audit-logs')) return Promise.resolve(json(200, [LOG]));
      return Promise.resolve(json(200, []));
    }));
    render(<AppProvider><SecurityBackupPage /></AppProvider>);
    // the shared date helper localizes digits: 27/11/2026 shows as Arabic-Indic
    const strip = (t: string) => t.replace(/[؜‎‏⁦-⁩]/g, '');
    await waitFor(() => {
      const txt = strip(document.body.textContent || '');
      expect((txt.match(/٢٧\/١١\/٢٠٢٦/g) || []).length).toBeGreaterThanOrEqual(2); // backup card + audit row
    });
    expect(strip(document.body.textContent || '')).not.toContain('27/11/2026');
  });

  // Pins a measured product decision, not an implementation detail: the audit log's Branch column is 148px,
  // the width the longest branch name in the seed needs (123px of text + 24px of px-3), so no branch name is
  // cut at 1280 or 1366. At the 80px it used to be, every row showed six characters; 120px still cut the
  // longest name by 27px. The Details column takes the rest of the fixed layout and still fits its own text
  // (595px into 626px at 1280). jsdom has no layout engine, so the guard is on the declared width class; the
  // real widths were measured in a browser (before/after in the PR).
  it('keeps the audit log Branch column at the 148px that fits the longest branch name', async () => {
    setup();
    const th = await screen.findByRole('columnheader', { name: /branch/i });
    expect(th.className).toContain('w-[148px]');
    expect(th.className).not.toContain('w-[120px]');
    expect(th.className).not.toContain('w-[80px]');
  });

  it('shows the error when the backups list fails to load', async () => {
    const errors: unknown[] = [];
    const onRej = (e: PromiseRejectionEvent) => { errors.push(e.reason); e.preventDefault(); };
    window.addEventListener('unhandledrejection', onRej);
    setup({ backupsStatus: 500 });
    expect(await screen.findByText(/Backups are unavailable/)).toBeInTheDocument();
    window.removeEventListener('unhandledrejection', onRej);
  });
});
