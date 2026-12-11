import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import App from '@/app/App';
import { json } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { pages: ['pos', 'reports'] } };

describe('the عربي button changes the screen without a reload', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
    window.location.hash = '#pos';
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      if (url.includes('/api/setup/state')) return Promise.resolve(json(200, { needs_setup: false, demo_mode: false }));
      return Promise.resolve(json(200, []));
    }));
  });

  it('switches the whole shell, header included, in one click', async () => {
    render(<App />);
    // The header toggle is in English mode and offers Arabic.
    const toggle = await screen.findByRole('button', { name: 'عربي' }, { timeout: 4000 });
    fireEvent.click(toggle);

    // The header itself flipped, which means the provider re-rendered the shell.
    expect(await screen.findByRole('button', { name: 'EN' })).toBeInTheDocument();
    // ... and the page body with it, without any reload.
    expect(await screen.findByPlaceholderText(/عميل: رقم \/ اسم \/ تليفون/)).toBeInTheDocument();
  });
});
