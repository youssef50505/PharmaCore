import { beforeEach, describe, expect, it, vi } from 'vitest';
import { json } from '@/test/helpers';

/**
 * The till used to download the catalogue twice in development (React StrictMode mounts the loading effect twice)
 * and only started at all when the cashier opened the till. One load per branch, shared, is what fixes both - and
 * the only thing allowed to replace a list already in hand is a deliberate `force`, because a stale price on a
 * selling screen is worse than waiting.
 */
const MEDS = [
  { id: 1, name_en: 'Ibuprofen', barcode: '111' },
  { id: 2, name_en: 'Augmentin', barcode: '222' },
];

function server() {
  const calls: string[] = [];
  let hold: (() => void) | null = null;
  const blocked = { on: false };
  vi.stubGlobal('fetch', vi.fn((url: string) => {
    if (url.includes('/api/medicines')) {
      calls.push(url);
      if (blocked.on) return new Promise((res) => { hold = () => res(json(200, MEDS)); });
      return Promise.resolve(json(200, MEDS));
    }
    return Promise.resolve(json(200, []));
  }));
  return { calls, release: () => hold?.(), blocked };
}

let mod: typeof import('@/shared/api/catalogue');

beforeEach(async () => {
  vi.resetModules();
  mod = await import('@/shared/api/catalogue');
});

describe('the catalogue is loaded once per branch', () => {
  it('shares one load between callers that ask at the same moment', async () => {
    const s = server();
    s.blocked.on = true;
    const a = mod.loadCatalogue(1);
    const b = mod.loadCatalogue(1);
    s.release();
    expect((await a)[0].name_en).toBe('Ibuprofen');
    expect((await b)[0].name_en).toBe('Ibuprofen');
    expect(s.calls.length).toBe(1);
  });

  it('asks for the selling view, which leaves the per-batch list out of the payload', async () => {
    const s = server();
    await mod.loadCatalogue(1);
    expect(s.calls[0]).toContain('view=pos');
  });

  it('answers a later caller from the list already in hand', async () => {
    const s = server();
    await mod.loadCatalogue(1);
    await mod.loadCatalogue(1);
    expect(s.calls.length).toBe(1);
    expect(mod.catalogueSnapshot(1)?.[0].barcode).toBe('111');
    expect(mod.catalogueLoadedAt(1)).toBeTypeOf('number');
  });

  it('reads again when a caller asks for a fresh list, which is what a resumed sale does', async () => {
    const s = server();
    await mod.loadCatalogue(1);
    await mod.loadCatalogue(1, { force: true });
    expect(s.calls.length).toBe(2);
  });

  it('keeps branches apart', async () => {
    const s = server();
    await mod.loadCatalogue(1);
    await mod.loadCatalogue(2);
    expect(s.calls.length).toBe(2);
    expect(s.calls[1]).toContain('branch_id=2');
  });

  it('drops what it held on forget, so a sign-out cannot leave another user a list', async () => {
    const s = server();
    await mod.loadCatalogue(1);
    mod.forgetCatalogue();
    expect(mod.catalogueSnapshot(1)).toBeNull();
    await mod.loadCatalogue(1);
    expect(s.calls.length).toBe(2);
  });

  it('does not keep a failed load, so the next attempt really asks the server', async () => {
    let n = 0;
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (!url.includes('/api/medicines')) return Promise.resolve(json(200, []));
      n += 1;
      return n === 1 ? Promise.reject(new TypeError('Failed to fetch')) : Promise.resolve(json(200, MEDS));
    }));
    await expect(mod.loadCatalogue(1)).rejects.toThrow();
    expect((await mod.loadCatalogue(1))[0].name_en).toBe('Ibuprofen');
    expect(n).toBe(2);
  });
});
