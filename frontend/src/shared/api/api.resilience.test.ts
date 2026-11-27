import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { apiDownload, apiRequest, setStoredToken } from '@/shared/api/api';

// these tests assert the Arabic client messages: the shared test setup pins English
beforeEach(() => localStorage.setItem('pharmacore_lang', 'ar'));

const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });

describe('network resilience', () => {
  beforeEach(() => { vi.stubGlobal('fetch', vi.fn()); localStorage.clear(); });
  afterEach(() => { vi.useRealTimers(); });

  it('a caller abort (navigation) rethrows AbortError, not the "connection problem" toast', async () => {
    const ac = new AbortController();
    (fetch as any).mockImplementation((_u: string, o: RequestInit) => new Promise((_r, rej) => {
      o.signal!.addEventListener('abort', () => rej(new DOMException('aborted', 'AbortError')));
    }));
    const p = apiRequest('/api/x', { signal: ac.signal });
    ac.abort();
    await expect(p).rejects.toMatchObject({ name: 'AbortError' });
  });

  it('a request that never answers times out with a clear Arabic message', async () => {
    vi.useFakeTimers();
    (fetch as any).mockImplementation((_u: string, o: RequestInit) => new Promise((_r, rej) => {
      o.signal!.addEventListener('abort', () => rej(new DOMException('aborted', 'AbortError')));
    }));
    const p = apiRequest('/api/x');
    const assertion = expect(p).rejects.toThrow('السيرفر تأخر');
    await vi.advanceTimersByTimeAsync(31_000);
    await assertion;
  });

  it('a timed-out write warns that it may have been saved', async () => {
    vi.useFakeTimers();
    (fetch as any).mockImplementation((_u: string, o: RequestInit) => new Promise((_r, rej) => {
      o.signal!.addEventListener('abort', () => rej(new DOMException('aborted', 'AbortError')));
    }));
    const p = apiRequest('/api/x', { method: 'POST', body: '{}' });
    const assertion = expect(p).rejects.toThrow('ممكن العملية تكون اتسجلت');
    await vi.advanceTimersByTimeAsync(61_000);
    await assertion;
  });

  it('a 422 with a list detail becomes readable text, not raw JSON', async () => {
    (fetch as any).mockResolvedValueOnce(json(422, { detail: [{ loc: ['body', 'amount'], msg: 'bad', type: 'x' }] }));
    await expect(apiRequest('/api/x', { method: 'POST', body: '{}' })).rejects.toThrow(/^(?!.*\{"loc").*/s);
  });

  it('a 200 with a broken JSON body gives an Arabic error', async () => {
    (fetch as any).mockResolvedValueOnce(new Response('<html', { status: 200, headers: { 'content-type': 'application/json' } }));
    await expect(apiRequest('/api/x')).rejects.toThrow('رد غير مفهوم');
  });

  it('503/504 from a proxy (HTML body) say the server is unavailable, in Arabic', async () => {
    (fetch as any).mockImplementation(() => Promise.resolve(new Response('<html>Bad Gateway</html>', { status: 502 })));
    await expect(apiRequest('/api/x')).rejects.toThrow('السيرفر');
  });

  it('downloads: network error and HTTP errors are Arabic, and 401 signs out like other calls', async () => {
    (fetch as any).mockRejectedValueOnce(new TypeError('Failed to fetch'));
    await expect(apiDownload('/api/export', 'a.csv')).rejects.toThrow('مشكلة في الاتصال');
    setStoredToken('t');
    const l = vi.fn(); window.addEventListener('pharmacore:unauthorized', l);
    (fetch as any).mockResolvedValueOnce(json(401, { detail: 'Not authenticated' }));
    await expect(apiDownload('/api/export', 'a.csv')).rejects.toThrow(/[\u0600-\u06FF]/);
    expect(l).toHaveBeenCalled();
    window.removeEventListener('pharmacore:unauthorized', l);
    (fetch as any).mockResolvedValueOnce(json(403, { detail: 'ممنوع' }));
    await expect(apiDownload('/api/export', 'a.csv')).rejects.toThrow('ممنوع');
  });

  it('retries a GET once after a 503, but never retries a write', async () => {
    (fetch as any).mockResolvedValueOnce(new Response('x', { status: 503 })).mockResolvedValueOnce(json(200, { ok: 1 }));
    await expect(apiRequest('/api/x')).resolves.toEqual({ ok: 1 });
    expect(fetch).toHaveBeenCalledTimes(2);
    (fetch as any).mockClear();
    (fetch as any).mockResolvedValue(new Response('x', { status: 503 }));
    await expect(apiRequest('/api/x', { method: 'POST', body: '{}' })).rejects.toThrow();
    expect(fetch).toHaveBeenCalledTimes(1);
  });
});
