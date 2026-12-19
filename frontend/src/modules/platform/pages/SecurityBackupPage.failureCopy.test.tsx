/**
 * What the pharmacist actually reads when a restore is refused (#1719).
 *
 * backupFailureText.test.ts pins the mapping; this one pins the screen to it. It renders the real page and fails if
 * the toast goes back to printing the server's own words - the SQLite integrity report - as the sentence.
 */
import React from 'react';
import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { SecurityBackupPage } from '@/modules/platform/pages/SecurityBackupPage';
import { json } from '@/test/helpers';

// The two heavy children have their own tests and their own fetches; this test is about the toast.
vi.mock('@/modules/platform/components/SystemHealthPanel', () => ({ default: () => null }));
vi.mock('@/modules/dashboard/components/FirstDayChecklist', () => ({ FirstDayChecklist: () => null }));

const SQLITE =
  'Backup file failed its integrity check: *** in database main ***\nFragmentation of 186 bytes reported as 0 on page 377\nOn tree page 2 cell 0: 2nd reference to page 5';

const user = {
  id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المالك', role: 'admin', branch_id: 1,
  branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: '', permissions: { pages: ['security'] },
};

function setup(status: number, body: unknown, lang: 'en' | 'ar' = 'en') {
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
    if (url.includes('/api/security/backups')) {
      return Promise.resolve(json(200, [{ filename: 'snap-2026-12-07.db', size_kb: 12, created_at: '2026-12-07T01:00:00' }]));
    }
    if (url.includes('/api/security/restore/')) return Promise.resolve(json(status, body));
    return Promise.resolve(json(200, []));
  }));
  localStorage.setItem('pharmacore_token', 'tok');
  localStorage.setItem('pharmacore_lang', lang);
  render(<AppProvider><SecurityBackupPage /></AppProvider>);
}

const clickButton = async (label: RegExp) => {
  const btn = await screen.findByRole('button', { name: label });
  fireEvent.click(btn);
};

describe('SecurityBackupPage failure copy', () => {
  beforeEach(() => {
    localStorage.clear();
    vi.stubGlobal('confirm', () => true);
  });
  afterEach(() => vi.unstubAllGlobals());

  it('a refused restore reads as a sentence, not as SQLite page numbers', async () => {
    setup(400, { code: 'backup_invalid', detail: SQLITE });
    await waitFor(() => expect(screen.getByText('snap-2026-12-07.db')).toBeInTheDocument());
    await clickButton(/Restore/);
    const alert = await screen.findByRole('alert');
    const lines = (alert.textContent || '').split('\n');
    expect(lines[0]).toBe(
      'This backup file is damaged and cannot be restored. Try another copy or take a fresh backup. Your database was not changed.',
    );
    expect(lines[0]).not.toContain('page 377');
    expect(lines[0]).not.toContain('Fragmentation');
    // support still gets the engine's own report, under the sentence
    expect(lines[1]).toContain('Fragmentation of 186 bytes');
  });

  it('a failed dry run says the file will not open, not that a restore was refused', async () => {
    setup(400, { code: 'backup_invalid', detail: SQLITE });
    await waitFor(() => expect(screen.getByText('snap-2026-12-07.db')).toBeInTheDocument());
    await clickButton(/^Check$/);
    const alert = await screen.findByRole('alert');
    const headline = (alert.textContent || '').split('\n')[0];
    expect(headline).toContain('will not open');
    expect(headline).not.toContain('cannot be restored');
    expect(headline).not.toContain('page 377');
  });

  it('the same refusal speaks Arabic when the shop runs in Arabic', async () => {
    setup(400, { code: 'backup_invalid', detail: SQLITE }, 'ar');
    await waitFor(() => expect(screen.getByText('snap-2026-12-07.db')).toBeInTheDocument());
    await clickButton(/استعادة/);
    const alert = await screen.findByRole('alert');
    const headline = (alert.textContent || '').split('\n')[0];
    expect(headline).toContain('تالف');
    expect(headline).toContain('ماتغيرتش');
    expect(headline).not.toContain('page 377');
  });

  it('a backup that is gone is not reported as damaged', async () => {
    setup(404, { code: 'backup_not_found', detail: 'Backup file not found.' });
    await waitFor(() => expect(screen.getByText('snap-2026-12-07.db')).toBeInTheDocument());
    await clickButton(/Restore/);
    const alert = await screen.findByRole('alert');
    const headline = (alert.textContent || '').split('\n')[0];
    expect(headline).toContain('not in the backup folder');
    expect(headline).not.toContain('damaged');
  });
});
