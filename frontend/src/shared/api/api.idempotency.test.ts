import fs from 'node:fs';
import path from 'node:path';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { apiRequest } from '@/shared/api/api';

function ok() {
  return new Response(JSON.stringify({ ok: true }), { status: 200, headers: { 'content-type': 'application/json' } });
}

/** Every Idempotency-Key value the wrapper actually put on the wire for call `n`, whatever its casing. */
function sentKeys(n: number): string[] {
  const init = (fetch as any).mock.calls[n][1] as RequestInit;
  const headers = (init.headers ?? {}) as Record<string, string>;
  return Object.entries(headers)
    .filter(([k]) => k.toLowerCase() === 'idempotency-key')
    .map(([, v]) => v);
}

function sentKey(n: number): string | undefined {
  return sentKeys(n)[0];
}

describe('Idempotency-Key on every POST', () => {
  beforeEach(() => {
    // a fresh Response per call: a body can only be read once
    vi.stubGlobal('fetch', vi.fn().mockImplementation(() => Promise.resolve(ok())));
  });

  it('adds a key to a POST that carries none', async () => {
    await apiRequest('/api/sales', { method: 'POST', body: '{}' });
    expect(sentKey(0)).toBeTruthy();
  });

  it('leaves a key the screen chose exactly as it is', async () => {
    await apiRequest('/api/sales', { method: 'POST', headers: { 'Idempotency-Key': 'basket-42' }, body: '{}' });
    expect(sentKeys(0)).toEqual(['basket-42']);
  });

  it('recognises the key header in any casing, and never sends a second one', async () => {
    // a path the old hardcoded list covered: the lowercase header must still be the only one sent
    await apiRequest('/api/purchases', { method: 'POST', headers: { 'idempotency-key': 'po-7' }, body: '{}' });
    expect(sentKeys(0)).toEqual(['po-7']);
  });

  it('two POSTs without a key get two different keys', async () => {
    await apiRequest('/api/clinical/acknowledge', { method: 'POST', body: '{}' });
    await apiRequest('/api/clinical/acknowledge', { method: 'POST', body: '{}' });
    const first = sentKey(0);
    const second = sentKey(1);
    expect(first).toBeTruthy();
    expect(second).toBeTruthy();
    expect(first).not.toBe(second);
  });

  it('a GET carries no key', async () => {
    await apiRequest('/api/medicines');
    expect(sentKey(0)).toBeUndefined();
  });

  it('keeps no second copy of the server path list', () => {
    const src = fs.readFileSync(path.resolve(__dirname, 'api.ts'), 'utf-8');
    expect(src).not.toContain('IDEMPOTENT_PATHS');
  });
});

describe('the screens that derive their own stable key still do', () => {
  const read = (relative: string) => fs.readFileSync(path.resolve(__dirname, relative), 'utf-8');

  it('the till keys a sale by its basket, so a second tap replays instead of selling again', () => {
    // the key is still the basket's own: the sale builds it once into `saleKey` (it has to survive the answer going
    // missing, so it cannot be rebuilt from a cart that may have moved on) and sends that
    const till = read('../../modules/pos/pages/POSPage.tsx');
    expect(till).toContain('saleKey = basketKey(checkoutSalt, saleBody)');
    expect(till).toContain("'Idempotency-Key': saleKey");
  });

  it('the return screen keys a return by its open form', () => {
    expect(read('../../modules/pos/components/ReturnInvoice.tsx')).toContain("'Idempotency-Key': idemKeyRef.current");
  });

  it('the customer payment form keys a payment by its open form', () => {
    expect(read('../../modules/customers/components/CustomerAccountModal.tsx')).toContain('idempotency_key: key.current');
  });
});
