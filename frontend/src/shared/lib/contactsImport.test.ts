import { afterEach, describe, expect, it, vi } from 'vitest';
import { fetchContactsRuns } from '@/shared/lib/contactsImport';
import { json } from '@/test/helpers';

// The runs list is how an operator checks what the last import actually did. It has to be scoped to
// the kind of contact being imported (customers vs suppliers) and it must stop asking when the dialog
// closes, or a slow answer lands on a screen that is gone.
describe('fetchContactsRuns', () => {
  afterEach(() => vi.restoreAllMocks());

  it('asks for the last 20 runs of the kind being imported', async () => {
    const calls: string[] = [];
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      calls.push(url);
      return Promise.resolve(json(200, [{ run_id: 9, kind: 'customers', created_at: '2026-12-08T10:00:00' }]));
    }));
    const runs = await fetchContactsRuns('customers');
    expect(calls).toEqual(['/api/contacts/import/runs?kind=customers&limit=20']);
    expect(runs).toHaveLength(1);
    expect(runs[0].run_id).toBe(9);
  });

  it('scopes suppliers to suppliers, not to the customers list', async () => {
    const calls: string[] = [];
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      calls.push(url);
      return Promise.resolve(json(200, []));
    }));
    await fetchContactsRuns('suppliers');
    expect(calls[0]).toContain('kind=suppliers');
  });

  it('stops when the caller aborts, and says nothing it would have to show', async () => {
    vi.stubGlobal('fetch', vi.fn((url: string, o?: RequestInit) => new Promise((_res, rej) => {
      o?.signal?.addEventListener('abort', () => rej(new DOMException('aborted', 'AbortError')));
    })));
    const ctl = new AbortController();
    const p = fetchContactsRuns('customers', ctl.signal);
    ctl.abort();
    await expect(p).rejects.toThrow();
  });
});
