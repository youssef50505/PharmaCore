import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '../context/AppContext';
import SystemHealthPanel from './SystemHealthPanel';

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });
const USER = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المالك', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: '', permissions: {} };
const STATUS = {
  generated_at: '2026-11-27T10:00:00', database: { engine: 'sqlite', size_mb: 1 }, last_backup: { filename: null, created_at: null, age_hours: null, count: 0 },
  errors: { server_errors_24h: 0, failed_logins_24h: 0 }, migrations: { state: 'not_tracked', current: null, head: 'x', pending: [] }, log_format: 'text',
};

function setup(diagStatus: number) {
  const calls: string[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    calls.push(url);
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, USER));
    if (url.includes('/api/admin/system-status')) return Promise.resolve(json(200, STATUS));
    if (url.includes('/api/admin/diagnostics')) {
      return Promise.resolve(diagStatus === 200
        ? new Response('{"bundle":"pharmacore-diagnostics"}', { status: 200, headers: { 'content-type': 'application/json', 'content-disposition': 'attachment; filename="pharmacore-diagnostics-1.json"' } })
        : json(diagStatus, { detail: 'no' }));
    }
    return Promise.resolve(json(200, {}));
  }));
  (URL as any).createObjectURL = vi.fn(() => 'blob:x');
  (URL as any).revokeObjectURL = vi.fn();
  localStorage.setItem('pharmacore_token', 'tok');
  render(<AppProvider><SystemHealthPanel /></AppProvider>);
  return calls;
}

describe('System Health diagnostics download', () => {
  it('downloads the bundle with one request', async () => {
    const calls = setup(200);
    fireEvent.click(await screen.findByTestId('diagnostics-download'));
    await waitFor(() => expect((URL as any).createObjectURL).toHaveBeenCalled());
    expect(calls.filter((u) => u.includes('/api/admin/diagnostics'))).toHaveLength(1);
  });

  it('shows an error when the download is refused', async () => {
    setup(403);
    fireEvent.click(await screen.findByTestId('diagnostics-download'));
    expect(await screen.findByRole('alert')).toBeInTheDocument();
  });
});
