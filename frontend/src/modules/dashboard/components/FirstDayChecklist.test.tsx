import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { FirstDayChecklist } from '@/modules/dashboard/components/FirstDayChecklist';
import { json } from '@/test/helpers';

const USER = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المالك', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: '', permissions: {} };
const step = (key: string, ok: boolean, page: string | null = null) => ({
  key, status: ok ? 'PASS' : 'FAIL', label_ar: `ع-${key}`, label_en: `en-${key}`, detail_ar: 'تم-d', detail_en: 'done-d',
  fix_ar: ok ? '' : 'اعمل-f', fix_en: ok ? '' : 'do-f', page,
});

function setup(body: unknown, status = 200) {
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, USER));
    if (url.includes('/api/admin/first-day')) return Promise.resolve(json(status, body));
    return Promise.resolve(json(200, {}));
  }));
  localStorage.setItem('pharmacore_token', 'tok');
  localStorage.setItem('pharmacore_lang', 'ar');
  render(<AppProvider><FirstDayChecklist /></AppProvider>);
}

describe('FirstDayChecklist', () => {
  it('progress counter uses Arabic-Indic digits in Arabic', async () => {
    setup({ steps: [step('a', true), step('b', false, 'employees'), step('c', false, null)], done: 1, total: 3, all_done: false });
    expect(await screen.findByText('١ من ٣ خلصوا')).toBeInTheDocument();
  });

  it('lists open steps with what to do and a Go button only when a page exists', async () => {
    setup({ steps: [step('a', true), step('b', false, 'employees'), step('c', false, null)], done: 1, total: 3, all_done: false });
    expect(await screen.findByTestId('first-day-b')).toHaveTextContent('اعمل-f');
    expect(screen.getByTestId('first-day-a')).toHaveAttribute('data-done', '1');
    expect(screen.getByTestId('first-day-a')).toHaveTextContent('تم-d');
    expect(screen.getAllByRole('button')).toHaveLength(1);
    expect(screen.getByText('١ من ٣ خلصوا')).toBeInTheDocument();
  });
  it('collapses to one green line when everything is done', async () => {
    setup({ steps: [step('a', true)], done: 1, total: 1, all_done: true });
    expect(await screen.findByTestId('first-day')).toHaveAttribute('data-all-done', '1');
    expect(screen.queryByTestId('first-day-a')).toBeNull();
  });
  it('renders nothing when the request fails', async () => {
    setup({}, 403);
    await new Promise((r) => setTimeout(r, 50));
    expect(screen.queryByTestId('first-day')).toBeNull();
  });
});
