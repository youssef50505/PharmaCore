import React, { useState } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { MergeCustomerModal } from '@/modules/customers/components/MergeCustomerModal';
import { json } from '@/test/helpers';

const me = { id: 1, username: 'u', full_name_en: 'U', full_name_ar: 'ي', role: 'owner', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: 'a@b.c' };
const customer = { id: 5, code: '5', name_en: 'Mona Adel', name_ar: 'منى عادل', phone: '0105', address: 'Cairo' };

/** The modal is opened from a button, so focus has somewhere to go back to. */
const Harness = ({ onMerged = () => {} }: { onMerged?: () => void }) => {
  const [open, setOpen] = useState(false);
  return (
    <div>
      <button onClick={() => setOpen(true)}>open merge</button>
      {open && <MergeCustomerModal customer={customer} onClose={() => setOpen(false)} onMerged={onMerged} />}
    </div>
  );
};

describe('MergeCustomerModal: it is a dialog, and Escape leaves without merging', () => {
  let calls: { url: string; method: string }[];
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
    calls = [];
    vi.stubGlobal('fetch', vi.fn((url: string, init?: RequestInit) => {
      calls.push({ url, method: String(init?.method || 'GET') });
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, me));
      return Promise.resolve(json(200, []));
    }));
  });

  it('takes focus inside, and Escape closes it without calling the merge', async () => {
    render(<AppProvider><Harness /></AppProvider>);
    const opener = screen.getByText('open merge');
    opener.focus();
    fireEvent.click(opener);

    const dialog = await screen.findByRole('dialog');
    expect(dialog.getAttribute('aria-modal')).toBe('true');
    expect(dialog).toHaveAccessibleName('Join two cards of the same person');
    expect(dialog.contains(document.activeElement)).toBe(true);

    fireEvent.keyDown(document, { key: 'Escape' });
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(document.activeElement).toBe(opener);
    // Escape must not have posted anything: a merge is irreversible
    expect(calls.filter((c) => c.method === 'POST')).toEqual([]);
  });

  it('a click on the backdrop closes it and a click inside does not', async () => {
    render(<AppProvider><Harness /></AppProvider>);
    fireEvent.click(screen.getByText('open merge'));
    const dialog = await screen.findByRole('dialog');

    fireEvent.click(dialog);
    expect(screen.getByRole('dialog')).toBeInTheDocument();

    fireEvent.click(dialog.parentElement as HTMLElement);
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  });
});
