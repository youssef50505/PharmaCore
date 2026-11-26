import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '../context/AppContext';
import { SessionHoursPanel } from './SessionHoursPanel';

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });
const USER = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المالك', role: 'admin', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'ر', email: '', permissions: {} };

describe('SessionHoursPanel', () => {
  it('shows daily hours and lets the owner fix a forgotten logout with a reason', async () => {
    const calls: { url: string; body?: string }[] = [];
    vi.stubGlobal('fetch', vi.fn((url: string, init?: RequestInit) => {
      calls.push({ url, body: init?.body as string | undefined });
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, USER));
      if (url.includes('/api/attendance/daily')) return Promise.resolve(json(200, { month: '2026-11', totals: [], days: [
        { user_id: 3, name_ar: 'عمر خالد', name_en: 'Omar', role: 'cashier', work_date: '2026-11-25', session_hours: 3.5, manual_hours: 1, overlap_hours: 0.5, hours: 4, has_overlap: true, sessions: 2, open: false },
      ] }));
      if (url.includes('/api/attendance/review')) return Promise.resolve(json(200, [
        { id: 9, user_id: 3, name_ar: 'عمر خالد', name_en: 'Omar', role: 'cashier', started_at: '2026-11-25T08:00:00', counted_end: '2026-11-25T08:12:00', counted_hours: 0.2, status: 'closed', end_reason: 'forgotten', needs_review: true },
      ]));
      if (url.includes('/api/sessions/9/correct')) return Promise.resolve(json(200, { id: 9 }));
      return Promise.resolve(json(200, {}));
    }));
    localStorage.setItem('pharmacore_token', 'tok');
    render(<AppProvider><SessionHoursPanel month="2026-11" /></AppProvider>);
    await waitFor(() => expect(screen.getAllByText(/عمر خالد|Omar/).length).toBeGreaterThan(0));
    expect(screen.getByText('4h 00m')).toBeInTheDocument();
    expect(screen.getByText(/تداخل|overlap/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /تصحيح|Correct/ }));
    fireEvent.change(screen.getByLabelText(/وقت الانصراف الصحيح|Correct end time/), { target: { value: '2026-11-25T16:00' } });
    fireEvent.change(screen.getByLabelText(/السبب|Reason/), { target: { value: 'نسي يسجل خروج' } });
    fireEvent.click(screen.getByRole('button', { name: /حفظ التصحيح|Save correction/ }));
    await waitFor(() => expect(calls.some((c) => c.url.includes('/api/sessions/9/correct'))).toBe(true));
    const body = JSON.parse(calls.find((c) => c.url.includes('/correct'))!.body!);
    expect(body.reason).toBe('نسي يسجل خروج');
    expect(body.ended_at).toBe('2026-11-25T16:00');
  });
});
