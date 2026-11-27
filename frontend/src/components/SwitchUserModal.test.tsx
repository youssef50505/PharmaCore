import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '../context/AppContext';
import { Layout } from './Layout';

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });

const U = (id: number, name: string, role: string) => ({
  id, username: name, full_name_en: name, full_name_ar: name, role, branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: '',
  permissions: { pages: ['dashboard', 'pos', 'hours'] },
});

describe('quick user switch', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'en');
  });

  it('switches with a PIN, swaps the token and keeps carts per user', async () => {
    localStorage.setItem('pharmacore_token', 'tok-admin');
    localStorage.setItem('pharmacore_pos_tabs_v2', '{"owner":"cart"}');
    const calls: { url: string; body?: any }[] = [];
    vi.stubGlobal('fetch', vi.fn((url: string, init?: RequestInit) => {
      calls.push({ url, body: init?.body ? JSON.parse(String(init.body)) : undefined });
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, U(1, 'Owner', 'admin')));
      if (url.includes('/api/auth/switch-roster')) return Promise.resolve(json(200, [
        { id: 1, full_name_en: 'Owner', full_name_ar: 'Owner', role: 'admin', has_pin: true },
        { id: 2, full_name_en: 'Nour', full_name_ar: 'Nour', role: 'cashier', has_pin: true },
      ]));
      if (url.includes('/api/auth/switch')) return Promise.resolve(json(200, { access_token: 'tok-nour', user: U(2, 'Nour', 'cashier') }));
      return Promise.resolve(json(200, []));
    }));
    render(<AppProvider><Layout><div>content</div></Layout></AppProvider>);

    fireEvent.click(await screen.findByLabelText('Switch user'));
    fireEvent.click(await screen.findByText('Nour'));
    for (const d of ['4', '8', '2', '1']) fireEvent.click(screen.getByRole('button', { name: d }));
    fireEvent.click(screen.getByRole('button', { name: 'Enter' }));

    await waitFor(() => expect(localStorage.getItem('pharmacore_token')).toBe('tok-nour'));
    expect(calls.find((c) => c.url.includes('/api/auth/switch') && !c.url.includes('roster'))?.body).toEqual({ user_id: 2, pin: '4821' });
    // the owner's cart is parked, the cashier starts with an empty one
    expect(localStorage.getItem('pharmacore_pos_tabs_v2')).toBeNull();
    expect(localStorage.getItem('pharmacore_draft_u1_pharmacore_pos_tabs_v2')).toBe('{"owner":"cart"}');
  });

  it('shows the server error and keeps the old user on a wrong PIN', async () => {
    localStorage.setItem('pharmacore_token', 'tok-admin');
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, U(1, 'Owner', 'admin')));
      if (url.includes('/api/auth/switch-roster')) return Promise.resolve(json(200, [{ id: 2, full_name_en: 'Nour', full_name_ar: 'Nour', role: 'cashier', has_pin: true }]));
      if (url.includes('/api/auth/switch')) return Promise.resolve(json(403, { detail: 'Wrong PIN or password.' }));
      return Promise.resolve(json(200, []));
    }));
    render(<AppProvider><Layout><div>content</div></Layout></AppProvider>);
    fireEvent.click(await screen.findByLabelText('Switch user'));
    fireEvent.click(await screen.findByText('Nour'));
    for (const d of ['1', '9', '3', '7']) fireEvent.click(screen.getByRole('button', { name: d }));
    fireEvent.click(screen.getByRole('button', { name: 'Enter' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Wrong PIN');
    expect(localStorage.getItem('pharmacore_token')).toBe('tok-admin');
  });

  it('opens from the lock screen event', async () => {
    localStorage.setItem('pharmacore_token', 'tok-admin');
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, U(1, 'Owner', 'admin')));
      return Promise.resolve(json(200, []));
    }));
    render(<AppProvider><Layout><div>content</div></Layout></AppProvider>);
    await screen.findByLabelText('Switch user');
    window.dispatchEvent(new Event('pharmacore:switch-user'));
    expect(await screen.findByRole('dialog')).toBeInTheDocument();
  });

  it('dialog keyboard behaviour: focus moves inside, Escape closes, focus returns to the opener', async () => {
    localStorage.setItem('pharmacore_token', 'tok-admin');
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, U(1, 'Owner', 'admin')));
      if (url.includes('/api/auth/switch-roster')) return Promise.resolve(json(200, [{ id: 2, full_name_en: 'Nour', full_name_ar: 'Nour', role: 'cashier', has_pin: true }]));
      return Promise.resolve(json(200, []));
    }));
    render(<AppProvider><Layout><div>content</div></Layout></AppProvider>);
    const opener = await screen.findByLabelText('Switch user');
    opener.focus();
    fireEvent.click(opener);
    const dlg = await screen.findByRole('dialog');
    expect(dlg.getAttribute('aria-modal')).toBe('true');
    expect(dlg.contains(document.activeElement)).toBe(true);
    fireEvent.keyDown(document, { key: 'Escape' });
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(document.activeElement).toBe(opener);
  });

  it('nudges a user without a PIN in shared mode, once per session', async () => {
    localStorage.setItem('pharmacore_token', 'tok-admin');
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, U(1, 'Owner', 'admin')));
      if (url.includes('/api/settings')) return Promise.resolve(json(200, { shared_device_mode: 'true' }));
      if (url.includes('/api/auth/switch-roster')) return Promise.resolve(json(200, [{ id: 1, full_name_en: 'Owner', full_name_ar: 'Owner', role: 'admin', has_pin: false }]));
      return Promise.resolve(json(200, []));
    }));
    render(<AppProvider><Layout><div>content</div></Layout></AppProvider>);
    expect(await screen.findByText(/This computer is shared/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Later' }));
    expect(screen.queryByText(/This computer is shared/)).not.toBeInTheDocument();
    expect(sessionStorage.getItem('pharmacore_pin_nudge_skip_1')).toBe('1');
  });
});
