import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { HelpGuideModal, GUIDE_STEPS } from '@/modules/dashboard/components/HelpGuideModal';

describe('HelpGuideModal', () => {
  it('shows every step in Arabic by default and closes', async () => {
    vi.stubGlobal('fetch', vi.fn(() => Promise.resolve(new Response('[]', { status: 200, headers: { 'content-type': 'application/json' } }))));
    localStorage.setItem('pharmacore_lang', 'ar');
    const onClose = vi.fn();
    render(<AppProvider><HelpGuideModal onClose={onClose} /></AppProvider>);
    expect(screen.getByText('دليل البدء السريع للمالك')).toBeTruthy();
    for (const s of GUIDE_STEPS) expect(screen.getAllByText(s.ar).length).toBeGreaterThan(0);
    await userEvent.click(screen.getByLabelText('إغلاق'));
    expect(onClose).toHaveBeenCalled();
  });
});
