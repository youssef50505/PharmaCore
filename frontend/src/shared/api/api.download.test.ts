import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { apiDownload, apiRequest, filenameFromDisposition, getStoredToken, setActiveUserId, setStoredToken } from '@/shared/api/api';
import { ERROR_MESSAGES } from '@/shared/api/errorMessages';

const blobResponse = (headers: Record<string, string> = {}) =>
  new Response('x', { status: 200, headers });
const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });

describe('filenameFromDisposition', () => {
  it('reads plain, quoted and RFC 5987 names, and falls back', () => {
    expect(filenameFromDisposition('attachment; filename=report.pdf', 'f.pdf')).toBe('report.pdf');
    expect(filenameFromDisposition('attachment; filename="my report.pdf"', 'f.pdf')).toBe('my report.pdf');
    expect(filenameFromDisposition("attachment; filename*=UTF-8''%D9%82%D8%B3%D9%8A%D9%85%D8%A9.pdf", 'f.pdf')).toBe('قسيمة.pdf');
    expect(filenameFromDisposition('attachment', 'f.pdf')).toBe('f.pdf');
    expect(filenameFromDisposition('', 'f.pdf')).toBe('f.pdf');
  });
});

describe('apiDownload', () => {
  beforeEach(() => {
    localStorage.clear();
    vi.stubGlobal('fetch', vi.fn());
    URL.createObjectURL = vi.fn(() => 'blob:x');
    URL.revokeObjectURL = vi.fn();
  });
  afterEach(() => {
    setActiveUserId(null);
    vi.useRealTimers();
  });

  it('sends the active user id like apiRequest', async () => {
    setStoredToken('tok');
    setActiveUserId(9);
    (fetch as any).mockResolvedValueOnce(blobResponse());
    await apiDownload('/api/x', 'x.csv');
    expect((fetch as any).mock.calls[0][1].headers['X-Active-User-Id']).toBe('9');
  });

  it('a locked session keeps the token and asks for the lock screen instead of signing out', async () => {
    setStoredToken('tok');
    const locked = vi.fn();
    const unauthorized = vi.fn();
    window.addEventListener('pharmacore:session-locked', locked);
    window.addEventListener('pharmacore:unauthorized', unauthorized);
    (fetch as any).mockResolvedValueOnce(json(401, { detail: 'session_locked' }));
    await expect(apiDownload('/api/x', 'x.csv')).rejects.toThrow();
    expect(getStoredToken()).toBe('tok');
    expect(locked).toHaveBeenCalledTimes(1);
    expect(unauthorized).not.toHaveBeenCalled();
    window.removeEventListener('pharmacore:session-locked', locked);
    window.removeEventListener('pharmacore:unauthorized', unauthorized);
  });

  it('a real 401 still signs out', async () => {
    setStoredToken('tok');
    const unauthorized = vi.fn();
    window.addEventListener('pharmacore:unauthorized', unauthorized);
    (fetch as any).mockResolvedValueOnce(json(401, { detail: 'Not authenticated' }));
    await expect(apiDownload('/api/x', 'x.csv')).rejects.toThrow(/[\u0600-\u06FF]/);
    expect(getStoredToken()).toBeNull();
    expect(unauthorized).toHaveBeenCalledTimes(1);
    window.removeEventListener('pharmacore:unauthorized', unauthorized);
  });

  it('announces a user mismatch (409)', async () => {
    setStoredToken('tok');
    const mismatch = vi.fn();
    window.addEventListener('pharmacore:user-mismatch', mismatch);
    (fetch as any).mockResolvedValueOnce(json(409, { detail: 'active_user_mismatch' }));
    await expect(apiDownload('/api/x', 'x.csv')).rejects.toThrow();
    expect(mismatch).toHaveBeenCalledTimes(1);
    window.removeEventListener('pharmacore:user-mismatch', mismatch);
  });

  it('revokes the blob url later, not before the click is handled', async () => {
    vi.useFakeTimers();
    (fetch as any).mockResolvedValueOnce(blobResponse({ 'content-disposition': 'attachment; filename=a.pdf' }));
    await apiDownload('/api/x', 'x.csv');
    expect(URL.revokeObjectURL).not.toHaveBeenCalled();
    vi.advanceTimersByTime(10_001);
    expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:x');
  });
});

describe('client error text follows the screen language', () => {
  beforeEach(() => vi.stubGlobal('fetch', vi.fn()));
  afterEach(() => localStorage.removeItem('pharmacore_lang'));
  it('English screen gets English text, Arabic (default) stays Arabic', async () => {
    (fetch as any).mockRejectedValue(new TypeError('Failed to fetch'));
    localStorage.setItem('pharmacore_lang', 'en');
    await expect(apiRequest('/api/x')).rejects.toThrow('Cannot reach the server');
    localStorage.removeItem('pharmacore_lang');
    await expect(apiRequest('/api/x')).rejects.toThrow('مشكلة في الاتصال');
  });

  it('a refused download shows the Arabic line the JSON path shows, not the English detail', async () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    setStoredToken('tok');
    (fetch as any).mockResolvedValueOnce(
      json(403, { code: 'medicine_not_found', detail: 'Medicine not found.' }),
    );
    await expect(apiDownload('/api/x', 'x.csv')).rejects.toThrow(ERROR_MESSAGES.medicine_not_found.ar);
  });

  it('a code the catalog does not know still shows the server detail', async () => {
    setStoredToken('tok');
    (fetch as any).mockResolvedValueOnce(json(409, { code: 'something_new', detail: 'A sentence nobody translated.' }));
    await expect(apiDownload('/api/x', 'x.csv')).rejects.toThrow('A sentence nobody translated.');
  });
});

describe('export rate limit wait (#2433)', () => {
  beforeEach(() => {
    localStorage.clear();
    setStoredToken('tok');
    vi.stubGlobal('fetch', vi.fn());
  });
  afterEach(() => localStorage.clear());

  const rateLimited = (headers: Record<string, string>) =>
    new Response(JSON.stringify({
      code: 'export_rate_limited',
      detail: 'Too many exports in a short time. Please wait and try again.',
    }), { status: 429, headers: { 'content-type': 'application/json', ...headers } });

  it('says the seconds from Retry-After in Arabic', async () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    (fetch as any).mockResolvedValueOnce(rateLimited({ 'Retry-After': '60' }));
    await expect(apiDownload('/api/reports/export', 'r.pdf'))
      .rejects.toThrow('طلبات التصدير كتير في وقت قصير. استنى 60 ثانية وحاول تاني.');
  });

  it('says the seconds from Retry-After in English', async () => {
    localStorage.setItem('pharmacore_lang', 'en');
    (fetch as any).mockResolvedValueOnce(rateLimited({ 'Retry-After': '45' }));
    await expect(apiDownload('/api/reports/export', 'r.pdf'))
      .rejects.toThrow('Too many exports in a short time. Wait 45 seconds and try again.');
  });

  it('falls back to the catalog line when Retry-After is missing or unusable', async () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    for (const header of [{}, { 'Retry-After': '' }, { 'Retry-After': 'soon' }, { 'Retry-After': '0' }, { 'Retry-After': '-5' }]) {
      (fetch as any).mockResolvedValueOnce(rateLimited(header));
      await expect(apiDownload('/api/reports/export', 'r.pdf')).rejects.toThrow(ERROR_MESSAGES.export_rate_limited.ar);
    }
  });

  it('leaves another refusal alone even when the header is present', async () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    (fetch as any).mockResolvedValueOnce(
      new Response(JSON.stringify({ code: 'export_in_progress', detail: 'Another export is running right now.' }),
        { status: 409, headers: { 'content-type': 'application/json', 'Retry-After': '30' } }),
    );
    await expect(apiDownload('/api/reports/export', 'r.pdf')).rejects.toThrow(ERROR_MESSAGES.export_in_progress.ar);
  });
});
