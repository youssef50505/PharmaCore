import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider, useApp } from '@/shared/state/AppContext';
import { json } from '@/test/helpers';

const ADMIN = { id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c' };

/**
 * A dialog as the app builds them: a full-screen overlay whose first child is the panel. The placement only reads
 * that shape, so the fixture is the whole contract, and this test stays inside shared/ instead of importing a page.
 */
function DialogFixture({ open }: { open: boolean }) {
  if (!open) return null;
  return (
    <div className="fixed inset-0 bg-slate-900/50 z-50 flex items-center justify-center p-4">
      <div className="bg-white rounded-3xl w-full max-w-2xl p-6">
        <h3>Dialog title</h3>
        <button type="button">Save</button>
      </div>
    </div>
  );
}

function Probe({ dialogOpen }: { dialogOpen: boolean }) {
  const { notify } = useApp();
  return (
    <>
      <button onClick={() => notify('رسالة تجريبية', 'success')}>toast</button>
      <DialogFixture open={dialogOpen} />
    </>
  );
}

const DIALOG_RECT = { top: 80, left: 200, width: 600, height: 600, right: 800, bottom: 680, x: 200, y: 80, toJSON: () => ({}) };
const EMPTY_RECT = { top: 0, left: 0, width: 0, height: 0, right: 0, bottom: 0, x: 0, y: 0, toJSON: () => ({}) };

function stubDialogLayout() {
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
    const own = this.className.includes('inset-0');
    const parent = (this.parentElement?.className ?? '').includes('inset-0');
    return (own ? DIALOG_RECT : parent ? DIALOG_RECT : EMPTY_RECT) as DOMRect;
  });
}

function zIndexOf(el: Element): number {
  const found = String((el as HTMLElement).className).split(' ').find((c) => c.startsWith('z-'));
  if (!found) return 0;
  const digits = found.replace(/[^0-9]/g, '');
  return digits ? Number(digits) : 0;
}

describe('toasts and dialogs', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'ar');
    localStorage.setItem('pharmacore_token', 'tok');
    vi.restoreAllMocks();
    vi.stubGlobal('fetch', vi.fn(() => Promise.resolve(json(200, []))));
  });

  it('keeps the toast in the corner, below every dialog, when no dialog is open', async () => {
    render(<AppProvider><Probe dialogOpen={false} /></AppProvider>);
    fireEvent.click(screen.getByRole('button', { name: 'toast' }));

    const toast = await screen.findByRole('status');
    expect(toast).toHaveAttribute('data-toast-layer', 'corner');
    // the corner layer is the one below every overlay: nothing on screen can cover it, so a dialog would sit on top
    for (const overlay of Array.from(document.querySelectorAll('.fixed.inset-0'))) {
      expect(zIndexOf(overlay), String(overlay.className)).toBeGreaterThan(zIndexOf(toast));
    }
  });

  it('shows the toast inside the open dialog, readable and clear of the action row', async () => {
    stubDialogLayout();
    render(<AppProvider><Probe dialogOpen /></AppProvider>);
    fireEvent.click(screen.getByRole('button', { name: 'toast' }));

    const toast = await screen.findByRole('status');
    await waitFor(() => expect(toast).toHaveAttribute('data-toast-layer', 'dialog'));

    const overlay = document.querySelector('.fixed.inset-0') as HTMLElement;
    expect(zIndexOf(toast)).toBeGreaterThan(zIndexOf(overlay));
    // full strength: no dimming class, so the pharmacist can read it against the panel
    expect(toast.className).not.toMatch(/opacity/);

    const top = Number.parseFloat(toast.style.top);
    const left = Number.parseFloat(toast.style.left);
    expect(top).toBeGreaterThan(DIALOG_RECT.top);
    expect(top).toBeLessThan(DIALOG_RECT.bottom - 200);
    expect(left).toBeGreaterThan(DIALOG_RECT.left);
    expect(left).toBeLessThan(DIALOG_RECT.right);
    expect(toast.textContent).toContain('رسالة تجريبية');
  });
});
