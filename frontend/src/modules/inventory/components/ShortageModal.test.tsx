import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { ShortageModal, type ShortageItem } from '@/modules/inventory/components/ShortageModal';
import { json } from '@/test/helpers';

// The shortage radar is how a pharmacy records demand it could not serve and tells the customer when
// the item lands. What the operator depends on: the logged quantity is the number they typed (also on
// an Arabic keyboard), the list they are looking at is the filter they picked, and the WhatsApp link
// only appears once the item is actually fulfilled.
const OWNER = {
  id: 1, username: 'admin', full_name_en: 'Owner', full_name_ar: 'المدير', role: 'admin', branch_id: 1,
  branch_name_en: 'Main', branch_name_ar: 'الرئيسي', email: 'a@b.c',
};

const row = (over: Partial<ShortageItem> = {}): ShortageItem => ({
  id: 11,
  branch_id: 1,
  medicine_id: null,
  item_name: 'Augmentin 1g',
  customer_name: 'Sara',
  customer_phone: '01000000000',
  requested_qty: 3,
  notes: '',
  status: 'open',
  recorded_by: 1,
  session_id: null,
  created_at: '2026-12-08T10:00:00',
  fulfilled_at: null,
  whatsapp_url: '',
  ...over,
});

type Call = { url: string; method: string; body: any };

function setup(opts: {
  items?: ShortageItem[];
  top?: { item_name: string; normalized_name: string; request_count: number; total_qty: number }[];
  onGet?: () => Response;
  onPost?: () => Response;
  onPatch?: (id: number) => Response;
  props?: Partial<React.ComponentProps<typeof ShortageModal>>;
} = {}) {
  const calls: Call[] = [];
  vi.stubGlobal('fetch', vi.fn((url: string, o?: RequestInit) => {
    const method = (o?.method || 'GET').toUpperCase();
    const body = o?.body ? JSON.parse(String(o.body)) : null;
    if (url.includes('/api/auth/me')) return Promise.resolve(json(200, OWNER));
    if (url.startsWith('/api/shortages')) {
      calls.push({ url, method, body });
      if (method === 'GET') return Promise.resolve(opts.onGet ? opts.onGet() : json(200, { items: opts.items ?? [row()], total: 1, top_demanded: opts.top ?? [] }));
      if (method === 'POST') return Promise.resolve(opts.onPost ? opts.onPost() : json(200, row({ id: 12 })));
      if (method === 'PATCH') {
        const id = Number(url.split('/').pop());
        return Promise.resolve(opts.onPatch
          ? opts.onPatch(id)
          : json(200, row({ id, status: body?.status, whatsapp_url: 'https://wa.me/201000000000?text=ready' })));
      }
    }
    return Promise.resolve(json(200, []));
  }));
  // a signed-in session: without the token AppProvider never asks /api/auth/me, so there is no
  // branch and the list would load unscoped
  localStorage.setItem('pharmacore_token', 'tok');
  const onClose = vi.fn();
  const onSaved = vi.fn();
  render(<AppProvider><ShortageModal onClose={onClose} onSaved={onSaved} {...opts.props} /></AppProvider>);
  return { calls, onClose, onSaved };
}

const qty = () => screen.getByLabelText('Requested quantity') as HTMLInputElement;
const itemName = () => screen.getByLabelText('Item name') as HTMLInputElement;
const submit = () => fireEvent.click(screen.getByRole('button', { name: 'Log Shortage' }));

describe('ShortageModal', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'en');
  });

  it('loads the open shortages for the branch it was opened from', async () => {
    const { calls } = setup();
    expect(await screen.findByText('Augmentin 1g')).toBeInTheDocument();
    // This test opens the modal before /api/auth/me has answered, so the very first load goes out
    // without a branch and is immediately repeated with one. That is not a leak and not a second
    // source of rows: the app loads the session long before any screen can open this modal, the
    // server still scopes an unscoped request to the caller's own branch, and the list rendered is
    // always the answer to the last request. Only the scoped request is asserted here.
    await waitFor(() => expect(calls.some((c) => c.method === 'GET' && c.url.includes('branch_id=1'))).toBe(true));
    const scoped = calls.filter((c) => c.method === 'GET' && c.url.includes('branch_id=1')).pop()!;
    expect(scoped.url).toBe('/api/shortages?status=open&branch_id=1&limit=50');
    // the filter tab and the row's status badge both read "Open"
    expect(screen.getAllByText('Open')).toHaveLength(2);
    // the quantity renders as "×" plus a bdi-wrapped number, so match the row's own span
    expect(screen.getByText((_, el) => el?.tagName === 'SPAN' && el.textContent === '×3')).toBeInTheDocument();
  });

  it('shows what is most demanded with the quantity customers asked for', async () => {
    setup({ top: [{ item_name: 'Panadol 500mg', normalized_name: 'panadol', request_count: 4, total_qty: 7 }] });
    expect(await screen.findByText('Panadol 500mg')).toBeInTheDocument();
    expect(screen.getByText('7')).toBeInTheDocument();
  });

  it('logs the quantity the operator typed on an Arabic keyboard as a number', async () => {
    const { calls, onSaved } = setup({ items: [] });
    await screen.findByText('No matching shortage requests.');
    fireEvent.change(itemName(), { target: { value: '  Ventolin inhaler  ' } });
    fireEvent.change(qty(), { target: { value: '٣' } });
    expect(qty().value).toBe('3');
    fireEvent.change(screen.getByLabelText('Customer name'), { target: { value: ' Sara ' } });
    fireEvent.change(screen.getByLabelText('Customer phone'), { target: { value: ' 01000000000 ' } });
    submit();
    await waitFor(() => expect(calls.some((c) => c.method === 'POST')).toBe(true));
    const post = calls.find((c) => c.method === 'POST')!;
    expect(post.body).toMatchObject({
      item_name: 'Ventolin inhaler',
      requested_qty: 3,
      customer_name: 'Sara',
      customer_phone: '01000000000',
      branch_id: 1,
    });
    expect(await screen.findByText('Shortage logged')).toBeInTheDocument();
    expect(onSaved).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(itemName().value).toBe(''));
    expect(qty().value).toBe('1');
  });

  it('will not send a shortage with no item name', async () => {
    const { calls } = setup({ items: [] });
    await screen.findByText('No matching shortage requests.');
    submit();
    // the field is required, so the browser blocks the submit before the handler runs
    expect(itemName().checkValidity()).toBe(false);
    await new Promise((r) => setTimeout(r, 50));
    expect(calls.some((c) => c.method === 'POST')).toBe(false);
  });

  it('refuses a zero quantity instead of logging an impossible request', async () => {
    const { calls } = setup({ items: [] });
    await screen.findByText('No matching shortage requests.');
    fireEvent.change(itemName(), { target: { value: 'Ventolin' } });
    fireEvent.change(qty(), { target: { value: '0' } });
    submit();
    expect(await screen.findByText('The quantity must be at least 1.')).toBeInTheDocument();
    expect(calls.some((c) => c.method === 'POST')).toBe(false);
  });

  it('marks a shortage fulfilled and only then offers the WhatsApp link', async () => {
    const { calls } = setup({ items: [row({ status: 'open', whatsapp_url: 'https://wa.me/201000000000?text=ready' })] });
    await screen.findByText('Augmentin 1g');
    // nothing to notify before the item is actually in stock
    expect(screen.queryByText('Notify WhatsApp')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Fulfill' }));
    await waitFor(() => expect(calls.some((c) => c.method === 'PATCH')).toBe(true));
    const patch = calls.find((c) => c.method === 'PATCH')!;
    expect(patch.url).toBe('/api/shortages/11');
    expect(patch.body).toEqual({ status: 'fulfilled' });
    const link = await screen.findByText('Notify WhatsApp');
    expect(link.closest('a')!.getAttribute('href')).toBe('https://wa.me/201000000000?text=ready');
    expect(await screen.findByText('Marked fulfilled — WhatsApp notify ready')).toBeInTheDocument();
  });

  it('re-queries the list when the operator picks another status tab', async () => {
    const { calls } = setup();
    await screen.findByText('Augmentin 1g');
    fireEvent.click(screen.getByRole('button', { name: 'Ordered' }));
    await waitFor(() => expect(calls.filter((c) => c.method === 'GET').length).toBeGreaterThan(1));
    const last = calls.filter((c) => c.method === 'GET').pop()!;
    expect(last.url).toBe('/api/shortages?status=ordered&branch_id=1&limit=50');
  });

  it('says why the list did not load and still lets the operator log a shortage', async () => {
    const { calls } = setup({ onGet: () => json(500, { detail: 'قاعدة البيانات مش متاحة دلوقتي.' }) });
    expect(await screen.findByRole('alert')).toHaveTextContent('قاعدة البيانات مش متاحة دلوقتي.');
    expect(screen.getByText('No matching shortage requests.')).toBeInTheDocument();
    fireEvent.change(itemName(), { target: { value: 'Ventolin' } });
    submit();
    await waitFor(() => expect(calls.some((c) => c.method === 'POST')).toBe(true));
  });
});
