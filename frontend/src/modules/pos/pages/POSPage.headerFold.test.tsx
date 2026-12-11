import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { POSPage } from '@/modules/pos/pages/POSPage';
import { json } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { pages: ['pos'] } };

/** #2535: under 1100px of window width the invoice header folds the customer name and the notes behind a
 *  "details" toggle. They must stay in the document (folded, not deleted) and the toggle must say when they hold
 *  something, so nobody completes an invoice with a name or a note the cashier cannot see. */
const stubWidth = (narrow: boolean) => {
  vi.stubGlobal('matchMedia', (q: string) => ({
    matches: narrow && q === '(max-width: 1099px)',
    media: q,
    onchange: null,
    addEventListener: () => {},
    removeEventListener: () => {},
    addListener: () => {},
    removeListener: () => {},
    dispatchEvent: () => false,
  }));
};

const boot = () => {
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
    return Promise.resolve(json(200, []));
  }));
};

describe('POS invoice header fold (#2535)', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
    boot();
  });

  it('folds the name and the notes on a narrow window, keeps them in the document, and flags what they hold', async () => {
    stubWidth(true);
    render(<AppProvider><POSPage /></AppProvider>);
    const toggle = await screen.findByTestId('pos-details-toggle');
    const name = document.getElementById('pos-header-name') as HTMLInputElement;
    const notes = document.getElementById('pos-header-notes') as HTMLTextAreaElement;
    expect(name).toBeTruthy();
    expect(notes).toBeTruthy();
    // folded, not deleted
    expect(name).toHaveClass('hidden');
    expect(notes).toHaveClass('hidden');
    expect(screen.queryByTestId('pos-details-badge')).toBeNull();

    // typing a name while folded leaves the fields usable and puts a marker on the toggle
    fireEvent.change(name, { target: { value: 'Ahmed' } });
    expect(screen.getByTestId('pos-details-badge')).toBeInTheDocument();
    expect(screen.getByTestId('pos-details-badge').getAttribute('aria-label')).toContain('Customer name');
    expect(name.value).toBe('Ahmed');

    // opening the disclosure brings the fields back
    fireEvent.click(toggle);
    expect(toggle.getAttribute('aria-expanded')).toBe('true');
    expect(name).not.toHaveClass('hidden');
    expect(notes).not.toHaveClass('hidden');
  });

  it('leaves the header alone on a wide window', async () => {
    stubWidth(false);
    render(<AppProvider><POSPage /></AppProvider>);
    await screen.findByText(/Invoice items|أصناف الفاتورة/);
    expect(screen.queryByTestId('pos-details-toggle')).toBeNull();
    expect(document.getElementById('pos-header-name')).not.toHaveClass('hidden');
    expect(document.getElementById('pos-header-notes')).not.toHaveClass('hidden');
  });
});
