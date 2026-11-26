import React from 'react';
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '../context/AppContext';
import { HoursPage } from './HoursPage';

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });

function setup(checkedIn: boolean) {
  const user = {
    id: 9, username: 'delivery', full_name_en: 'Del', full_name_ar: 'د', role: 'delivery', branch_id: 1,
    branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: '', permissions: { pages: ['hours'] },
  };
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, user));
    if (url.includes('/api/attendance/me')) {
      return Promise.resolve(json(200, { checked_in_now: checkedIn, days_worked: 3, total_hours: 12.5, records: [] }));
    }
    return Promise.resolve(json(200, []));
  }));
  localStorage.setItem('pharmacore_token', 'tok');
  localStorage.setItem('pharmacore_lang', 'en');
  render(<AppProvider><HoursPage /></AppProvider>);
}

describe('HoursPage check-in toggle', () => {
  beforeEach(() => localStorage.clear());

  it('offers check-in when the employee is out', async () => {
    setup(false);
    await waitFor(() => expect(screen.getByRole('button', { name: 'Check in' })).toBeInTheDocument());
  });

  it('offers check-out when the employee is in, with a named month picker', async () => {
    setup(true);
    await waitFor(() => expect(screen.getByRole('button', { name: 'Check out' })).toBeInTheDocument());
    expect(screen.getByLabelText('Month')).toBeInTheDocument();
  });
});
