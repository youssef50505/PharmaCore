import { beforeEach, describe, expect, it, vi } from 'vitest';
import { apiRequest } from '@/shared/api/api';

function ok() {
  return new Response(JSON.stringify({ ok: true }), { status: 200, headers: { 'content-type': 'application/json' } });
}

function refusal(status: number, code: string) {
  return new Response(JSON.stringify({ code, detail: code, detail_ar: 'الفاتورة دي اتسجلت خلاص' }), {
    status,
    headers: { 'content-type': 'application/json' },
  });
}

/** The Idempotency-Key the wrapper actually put on the wire for call `n`, whatever its casing. */
function sentKey(n: number): string | undefined {
  const init = (fetch as any).mock.calls[n][1] as RequestInit;
  const headers = (init.headers ?? {}) as Record<string, string>;
  return Object.entries(headers)
    .filter(([k]) => k.toLowerCase() === 'idempotency-key')
    .map(([, v]) => v)[0];
}

const SALE = JSON.stringify({ branch_id: 1, items: [{ medicine_id: 9, qty: 2 }], payment_method: 'cash' });

/**
 * One submit, one key - and one sale per submit.
 *
 * The rule the till depends on: the key of an attempt changes only after the server confirms it, so a retry of the
 * same attempt (dropped connection, reload, second tap) is the same document, while the next sale - even with the
 * exact same items and amounts - is a new document. A key derived from the body alone would swallow that second
 * sale; a key minted per request would record the first one twice.
 */
describe('the retry key of a POST the screen did not key itself', () => {
  beforeEach(() => {
    sessionStorage.clear();
    localStorage.setItem('pharmacore_lang', 'ar');
  });

  it('keeps one key when the same attempt is retried after a dropped connection', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn()
        .mockRejectedValueOnce(new TypeError('Failed to fetch'))
        .mockResolvedValueOnce(ok()),
    );
    await apiRequest('/api/sales', { method: 'POST', body: SALE }).catch(() => undefined);
    await apiRequest('/api/sales', { method: 'POST', body: SALE });
    expect(sentKey(0)).toBeTruthy();
    expect(sentKey(1)).toBe(sentKey(0));
  });

  it('gives two identical sales in a row two different keys, so the second one is recorded', async () => {
    vi.stubGlobal('fetch', vi.fn().mockImplementation(() => Promise.resolve(ok())));
    await apiRequest('/api/sales', { method: 'POST', body: SALE });
    await apiRequest('/api/sales', { method: 'POST', body: SALE });
    expect(sentKey(0)).toBeTruthy();
    expect(sentKey(1)).toBeTruthy();
    expect(sentKey(1)).not.toBe(sentKey(0));
  });

  it('gives a corrected sale a different key, so it is not refused as a reuse of the failed one', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn()
        .mockRejectedValueOnce(new TypeError('Failed to fetch'))
        .mockResolvedValueOnce(ok()),
    );
    await apiRequest('/api/sales', { method: 'POST', body: SALE }).catch(() => undefined);
    const corrected = JSON.stringify({ branch_id: 1, items: [{ medicine_id: 9, qty: 3 }], payment_method: 'cash' });
    await apiRequest('/api/sales', { method: 'POST', body: corrected });
    expect(sentKey(1)).not.toBe(sentKey(0));
  });

  it('keeps the key of a failed attempt out of the next path: one document, one key', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn()
        .mockRejectedValueOnce(new TypeError('Failed to fetch'))
        .mockResolvedValueOnce(ok()),
    );
    await apiRequest('/api/sales', { method: 'POST', body: SALE }).catch(() => undefined);
    await apiRequest('/api/purchases', { method: 'POST', body: SALE });
    expect(sentKey(1)).not.toBe(sentKey(0));
  });

  it('moves to a new key after the server says the key already belongs to a recorded document', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn()
        .mockResolvedValueOnce(refusal(422, 'idempotency_key_reused'))
        .mockResolvedValueOnce(ok()),
    );
    await apiRequest('/api/sales', { method: 'POST', body: SALE }).catch(() => undefined);
    await apiRequest('/api/sales', { method: 'POST', body: SALE });
    expect(sentKey(1)).not.toBe(sentKey(0));
  });

  it('holds the key in the tab, not in the module: a reload finds the same one', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValueOnce(new TypeError('Failed to fetch')).mockResolvedValueOnce(ok()));
    await apiRequest('/api/sales', { method: 'POST', body: SALE }).catch(() => undefined);
    vi.resetModules();
    const fresh = await import('@/shared/api/api');
    await fresh.apiRequest('/api/sales', { method: 'POST', body: SALE });
    expect(sentKey(1)).toBe(sentKey(0));
  });

  it('still sends a key when the tab cannot store one, instead of failing the sale', async () => {
    const thrower = {
      getItem: () => { throw new Error('denied'); },
      setItem: () => { throw new Error('denied'); },
      removeItem: () => { throw new Error('denied'); },
    };
    vi.stubGlobal('sessionStorage', thrower);
    vi.stubGlobal('fetch', vi.fn().mockImplementation(() => Promise.resolve(ok())));
    await apiRequest('/api/sales', { method: 'POST', body: SALE });
    await apiRequest('/api/sales', { method: 'POST', body: SALE });
    expect(sentKey(0)).toBeTruthy();
    expect(sentKey(1)).toBeTruthy();
  });
});
