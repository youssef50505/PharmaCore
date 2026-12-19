import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { AppProvider, useApp } from '@/shared/state/AppContext';
import { POSPage } from '@/modules/pos/pages/POSPage';
import { json } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c', permissions: { pages: ['pos'] } };

function LangToggle() {
  const { lang, toggleLang } = useApp();
  return <button onClick={toggleLang}>{lang === 'en' ? 'عربي' : 'EN'}</button>;
}

describe('the language toggle takes effect on the POS page without a reload', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, ADMIN));
      return Promise.resolve(json(200, []));
    }));
  });

  it('shows the POS page in Arabic the moment the toggle is pressed', async () => {
    render(<AppProvider><LangToggle /><POSPage /></AppProvider>);
    expect(await screen.findByPlaceholderText(/Customer: no\. \/ name \/ phone/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'عربي' }));

    expect(await screen.findByPlaceholderText(/عميل: رقم \/ اسم \/ تليفون/)).toBeInTheDocument();
    expect(screen.queryByPlaceholderText(/Customer: no\. \/ name \/ phone/)).toBeNull();
  });
});
