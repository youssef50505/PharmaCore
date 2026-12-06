import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AppProvider } from '@/shared/state/AppContext';
import { MergeCustomerModal } from '@/modules/customers/components/MergeCustomerModal';
import { json } from '@/test/helpers';

const me = { id: 1, username: 'u', full_name_en: 'U', full_name_ar: 'ي', role: 'admin', branch_id: 1, branch_name_en: 'M', branch_name_ar: 'م', email: 'a@b.c' };
const source = { id: 5, name_en: 'Mona Adel', name_ar: 'منى عادل', phone: '01055550101', debt_balance: 250, loyalty_points: 30 };
const target = { id: 9, name_en: 'Mona Adel', name_ar: 'منى عادل', phone: '01055550102', debt_balance: 100, loyalty_points: 5 };
const previewBody = {
  source: { ...source, rows: {} }, target: { ...target, rows: {} },
  moves: { invoices: 3, payments: 1, policies: 0, held: 0, opening: 0 },
  after: { debt: 350, points: 35, invoices: 3 }, warnings: [], snapshot: 'abc123',
};

function setup(mergeAnswer?: Response) {
  const calls: { url: string; body: any }[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string, init?: RequestInit) => {
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, me));
    if (url.includes('/api/customers/merge/preview')) {
      calls.push({ url, body: JSON.parse(String(init?.body || '{}')) });
      return Promise.resolve(json(200, previewBody));
    }
    if (url.includes('/api/customers/merge')) {
      calls.push({ url, body: JSON.parse(String(init?.body || '{}')) });
      return Promise.resolve(mergeAnswer || json(200, { status: 'merged' }));
    }
    if (url.includes('/api/customers')) return Promise.resolve(json(200, [target]));
    return Promise.resolve(json(200, []));
  }));
  const onMerged = vi.fn();
  render(<AppProvider><MergeCustomerModal customer={source} onClose={() => {}} onMerged={onMerged} /></AppProvider>);
  return { calls, onMerged };
}

describe('MergeCustomerModal', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_token', 'tok');
    localStorage.setItem('pharmacore_lang', 'en');
    vi.restoreAllMocks();
  });

  it('shows both cards and what moves before anything is merged', async () => {
    const { calls } = setup();
    await userEvent.type(screen.getByLabelText(/search by name or phone/i), 'Mona');
    await userEvent.click(await screen.findByRole('button', { name: /Mona Adel/ }));
    await waitFor(() => expect(calls.some((c) => c.url.includes('/merge/preview'))).toBe(true));
    expect(await screen.findByText(/3 invoices/)).toBeInTheDocument();
    // the two balances added up, whatever the money format wraps around them
    expect(document.body.textContent).toMatch(/350/);
    expect(calls.some((c) => c.url.endsWith('/api/customers/merge'))).toBe(false);
  });

  it('sends the preview snapshot when the admin merges', async () => {
    const { calls, onMerged } = setup();
    await userEvent.type(screen.getByLabelText(/search by name or phone/i), 'Mona');
    await userEvent.click(await screen.findByRole('button', { name: /Mona Adel/ }));
    await userEvent.click(await screen.findByRole('button', { name: /merge the two cards/i }));
    await waitFor(() => expect(onMerged).toHaveBeenCalled());
    const mergeCall = calls.find((c) => c.url.endsWith('/api/customers/merge'))!;
    expect(mergeCall.body).toEqual({ source_id: 5, target_id: 9, snapshot: 'abc123' });
  });

  it('refreshes the cards instead of merging when one changed in between', async () => {
    const { calls, onMerged } = setup(json(409, { detail: 'One of the two cards changed after the preview. Preview the merge again.', code: 'customer_merge_stale' }));
    await userEvent.type(screen.getByLabelText(/search by name or phone/i), 'Mona');
    await userEvent.click(await screen.findByRole('button', { name: /Mona Adel/ }));
    await userEvent.click(await screen.findByRole('button', { name: /merge the two cards/i }));
    await waitFor(() => expect(calls.filter((c) => c.url.includes('/merge/preview')).length).toBe(2));
    expect(onMerged).not.toHaveBeenCalled();
  });
});
