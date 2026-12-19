import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { BranchDeleteDialog } from '@/modules/platform/components/BranchDeleteDialog';
import { json } from '@/test/helpers';
import type { BranchItem } from '@/shared/types';

// Owner-only and unrecoverable: one click removes the branch with its sales, purchases, stock and
// shifts. These tests hold the two things that matter to the operator - that the delete cannot be
// sent until the name is typed exactly, and that a server refusal leaves the dialog open, says the
// server's own reason, and leaves the typed confirmation in place.
const BRANCH: BranchItem = {
  id: 7,
  name_en: 'Maadi',
  name_ar: 'المعادي',
  code: 'BR-7',
  address: '',
  phone: '',
  manager_name: '',
  is_main: false,
  is_active: true,
  total_sales: 12345.5,
  total_transactions: 812,
  active_stock_units: 48,
};

const OWNER = {
  id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1,
  branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c',
};

type Answer = { status: number; body: unknown };

function setup(answer: Answer = { status: 200, body: { deleted: true } }, branch: BranchItem = BRANCH) {
  const calls: { url: string; method: string }[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string, o?: RequestInit) => {
    const method = (o?.method || 'GET').toUpperCase();
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, OWNER));
    if (method === 'DELETE') {
      calls.push({ url, method });
      return Promise.resolve(json(answer.status, answer.body));
    }
    return Promise.resolve(json(200, []));
  }));
  const onClose = vi.fn();
  const onDeleted = vi.fn();
  render(<AppProvider><BranchDeleteDialog branch={branch} onClose={onClose} onDeleted={onDeleted} /></AppProvider>);
  return { calls, onClose, onDeleted };
}

const confirmBox = () => screen.getByLabelText(/Type the branch name to confirm/) as HTMLInputElement;
const deleteButton = () => screen.getByRole('button', { name: 'Delete permanently' }) as HTMLButtonElement;

describe('BranchDeleteDialog', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'en');
  });

  it('names the branch and shows what the operator is about to lose, before anything is typed', async () => {
    setup();
    expect(await screen.findByText('Delete branch')).toBeInTheDocument();
    // the name appears in the warning sentence and again in the confirmation label
    expect(screen.getAllByText('Maadi').length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText('(BR-7)')).toBeInTheDocument();
    // the sales figure and the stock count are the two numbers the owner checks before deleting
    expect(screen.getByText('EGP 12,345.50')).toBeInTheDocument();
    expect(screen.getByText('48 units')).toBeInTheDocument();
    expect(deleteButton()).toBeDisabled();
  });

  it('arms the delete only on the exact name, Arabic name or code, ignoring case and surrounding spaces', async () => {
    setup();
    fireEvent.change(confirmBox(), { target: { value: 'maad' } });
    expect(deleteButton()).toBeDisabled();
    fireEvent.change(confirmBox(), { target: { value: '  MAADI  ' } });
    expect(deleteButton()).toBeEnabled();
    fireEvent.change(confirmBox(), { target: { value: 'المعادي' } });
    expect(deleteButton()).toBeEnabled();
    fireEvent.change(confirmBox(), { target: { value: 'br-7' } });
    expect(deleteButton()).toBeEnabled();
    fireEvent.change(confirmBox(), { target: { value: '' } });
    expect(deleteButton()).toBeDisabled();
  });

  it('sends one DELETE carrying the typed confirmation, then refreshes the list and closes', async () => {
    const { calls, onClose, onDeleted } = setup();
    fireEvent.change(confirmBox(), { target: { value: 'Maadi' } });
    fireEvent.click(deleteButton());
    await waitFor(() => expect(onDeleted).toHaveBeenCalledTimes(1));
    expect(calls).toHaveLength(1);
    expect(calls[0].method).toBe('DELETE');
    expect(calls[0].url).toBe('/api/branches/7?confirm=Maadi');
    expect(await screen.findByText('Branch and its data deleted')).toBeInTheDocument();
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('percent-encodes an Arabic confirmation so the server can compare it', async () => {
    const { calls } = setup();
    fireEvent.change(confirmBox(), { target: { value: 'المعادي' } });
    fireEvent.click(deleteButton());
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0].url).toBe(`/api/branches/7?confirm=${encodeURIComponent('المعادي')}`);
  });

  it('keeps the dialog open and says the server reason when the branch still has posted documents', async () => {
    const refusal = 'لا يمكن مسح الفرع: أرصدة 3 عميل/مورد مشروحة بفواتير أو دفعات هتتمسح مع الفرع. سدّد الرصيد أو اعمل تسوية الأول، وبعدها امسح الفرع.';
    const { onClose, onDeleted } = setup({ status: 400, body: { detail: refusal, code: 'branch_has_party_balance' } });
    fireEvent.change(confirmBox(), { target: { value: 'Maadi' } });
    fireEvent.click(deleteButton());
    expect(await screen.findByText(refusal)).toBeInTheDocument();
    // nothing was deleted and the screen did not navigate away
    expect(onDeleted).not.toHaveBeenCalled();
    expect(onClose).not.toHaveBeenCalled();
    expect(screen.getByText('Delete branch')).toBeInTheDocument();
    // the typed confirmation survives, so the operator can see what they typed and fix the cause
    await waitFor(() => expect(confirmBox().value).toBe('Maadi'));
    // and the button is live again rather than stuck on "busy"
    expect(deleteButton()).toBeEnabled();
  });

  it('stays open when the delete never reached the server', async () => {
    vi.stubGlobal('fetch', vi.fn((url: string, o?: RequestInit) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, OWNER));
      if ((o?.method || 'GET').toUpperCase() === 'DELETE') return Promise.reject(new TypeError('network down'));
      return Promise.resolve(json(200, []));
    }));
    const onClose = vi.fn();
    const onDeleted = vi.fn();
    render(<AppProvider><BranchDeleteDialog branch={BRANCH} onClose={onClose} onDeleted={onDeleted} /></AppProvider>);
    fireEvent.change(confirmBox(), { target: { value: 'Maadi' } });
    fireEvent.click(deleteButton());
    expect(await screen.findByRole('alert')).toHaveTextContent('Cannot reach the server. Check the network and try again.');
    expect(onDeleted).not.toHaveBeenCalled();
    expect(onClose).not.toHaveBeenCalled();
    expect(deleteButton()).toBeEnabled();
  });

  it('sends one DELETE when the button is tapped twice while the first is still in flight', async () => {
    let release: (r: Response) => void = () => {};
    const calls: string[] = [];
    vi.stubGlobal('fetch', vi.fn((url: string, o?: RequestInit) => {
      if (url.includes('/api/auth/me')) return Promise.resolve(json(200, OWNER));
      if ((o?.method || 'GET').toUpperCase() === 'DELETE') {
        calls.push(url);
        return new Promise<Response>((res) => { release = res; });
      }
      return Promise.resolve(json(200, []));
    }));
    const onDeleted = vi.fn();
    render(<AppProvider><BranchDeleteDialog branch={BRANCH} onClose={() => {}} onDeleted={onDeleted} /></AppProvider>);
    fireEvent.change(confirmBox(), { target: { value: 'Maadi' } });
    fireEvent.click(deleteButton());
    fireEvent.click(deleteButton());
    fireEvent.click(deleteButton());
    await waitFor(() => expect(deleteButton()).toBeDisabled());
    expect(calls).toHaveLength(1);
    release(json(200, { deleted: true }));
    await waitFor(() => expect(onDeleted).toHaveBeenCalledTimes(1));
  });

  it('closes on Escape without sending anything', async () => {
    const { calls, onClose } = setup();
    fireEvent.keyDown(document, { key: 'Escape' });
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    expect(calls).toHaveLength(0);
  });
});
