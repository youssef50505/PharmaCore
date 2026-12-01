import React from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { RotaCompare } from '@/modules/hr/components/RotaCompare';

const json = (b: unknown) => new Response(JSON.stringify(b), { status: 200, headers: { 'content-type': 'application/json' } });
const row = (name: string) => ({ user_id: 1, name_ar: name, name_en: name, scheduled_hours: 8, scheduled_so_far: 8, actual_hours: 8, difference: 0, late_count: 0, late_minutes: 0, early_leave_count: 0, early_leave_minutes: 0, absent_count: 0 });

describe('RotaCompare', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('ignores a slow answer for a month that was replaced', async () => {
    let releaseOld: (r: Response) => void = () => {};
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('month=2026-10')) return new Promise<Response>((res) => { releaseOld = res; });
      if (url.includes('month=2026-11')) return Promise.resolve(json({ employees: [row('Nour')] }));
      return Promise.resolve(json({}));
    }));
    const { rerender } = render(<AppProvider><RotaCompare month="2026-10" /></AppProvider>);
    rerender(<AppProvider><RotaCompare month="2026-11" /></AppProvider>);
    await waitFor(() => expect(screen.getByText('Nour')).toBeInTheDocument());
    releaseOld(json({ employees: [row('Old')] }));
    await new Promise((r) => setTimeout(r, 20));
    expect(screen.queryByText('Old')).toBeNull();
    expect(screen.getByText('Nour')).toBeInTheDocument();
  });

  it('shows hours and counts in Arabic-Indic digits in AR mode', async () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (url.includes('/api/rota/compare')) return Promise.resolve(json({ employees: [{ ...row('نور'), actual_hours: 7.5, late_count: 2, late_minutes: 15 }] }));
      return Promise.resolve(json({}));
    }));
    render(<AppProvider><RotaCompare month="2026-11" /></AppProvider>);
    const strip = (s: string) => s.replace(/[؜‎‏⁦-⁩]/g, '');
    await waitFor(() => {
      const txt = strip(document.body.textContent || '');
      expect(txt).toContain('٧٫٥'); // actual hours
      expect(txt).toContain('٢ (١٥ د)'); // late count + minutes
    });
    expect(strip(document.body.textContent || '')).not.toContain('7.5');
  });
});
