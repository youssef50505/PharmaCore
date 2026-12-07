import { beforeEach, describe, expect, it, vi } from 'vitest';
import { apiRequest, fetchAllMedicines, setActiveUserId, getStoredToken, setStoredToken } from '@/shared/api/api';

// these tests assert the Arabic client messages: the shared test setup pins English
beforeEach(() => localStorage.setItem('pharmacore_lang', 'ar'));

function jsonResponse(status: number, body: unknown) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  });
}

describe('token storage', () => {
  it('stores, reads and clears the token', () => {
    expect(getStoredToken()).toBeNull();
    setStoredToken('abc123');
    expect(getStoredToken()).toBe('abc123');
    setStoredToken(null);
    expect(getStoredToken()).toBeNull();
  });
});

describe('apiRequest refusals', () => {
  beforeEach(() => {
    vi.stubGlobal('fetch', vi.fn());
  });

  it('carries the status and the code on the error, and says the refusal in Arabic', async () => {
    (fetch as any).mockResolvedValueOnce(jsonResponse(422, {
      detail: 'Changing the selling price from 100.00 to 320.00 is +220.0%, above the 25% limit. Confirm the new price to save it.',
      code: 'price_change_needs_approval',
    }));

    const err: any = await apiRequest('/api/medicines/1', { method: 'PUT', body: '{}' }).catch((e) => e);

    expect(err.status).toBe(422);
    expect(err.code).toBe('price_change_needs_approval');
    // before: the server's English sentence reached an Arabic screen word for word. Now the code has its own Arabic
    // line (#1969 follow-up), and the numbers are the dialog's job, not this layer's.
    expect(err.message).toContain('الموافقة');
  });

  it('keeps the server message when the code has no Arabic line', async () => {
    (fetch as any).mockResolvedValueOnce(jsonResponse(400, { detail: 'Some refusal nobody has translated yet.', code: 'not_a_mapped_code' }));

    const err: any = await apiRequest('/api/things').catch((e) => e);

    expect(err.message).toBe('Some refusal nobody has translated yet.');
  });

  it('leaves the code undefined when the answer carries none', async () => {
    (fetch as any).mockResolvedValueOnce(jsonResponse(500, { detail: 'boom' }));

    const err: any = await apiRequest('/api/things').catch((e) => e);

    expect(err.status).toBe(500);
    expect(err.code).toBeUndefined();
  });
});

describe('apiRequest', () => {
  beforeEach(() => {
    vi.stubGlobal('fetch', vi.fn());
  });

  it('sends the bearer token and JSON headers', async () => {
    setStoredToken('tok-1');
    (fetch as any).mockResolvedValueOnce(jsonResponse(200, { ok: true }));

    const out = await apiRequest('/api/things', { method: 'POST', body: JSON.stringify({ a: 1 }) });

    expect(out).toEqual({ ok: true });
    const [url, opts] = (fetch as any).mock.calls[0];
    expect(url).toBe('/api/things');
    expect(opts.headers['Authorization']).toBe('Bearer tok-1');
    expect(opts.headers['Content-Type']).toBe('application/json');
  });

  it('sends X-Active-User-Id and announces a user mismatch (409 active_user_mismatch)', async () => {
    setStoredToken('tok-2');
    setActiveUserId(7);
    const listener = vi.fn();
    window.addEventListener('pharmacore:user-mismatch', listener);
    (fetch as any).mockResolvedValueOnce(jsonResponse(409, { detail: 'active_user_mismatch' }));
    await expect(apiRequest('/api/sales', { method: 'POST', body: '{}' })).rejects.toThrow('active_user_mismatch');
    const [, opts] = (fetch as any).mock.calls[0];
    expect(opts.headers['X-Active-User-Id']).toBe('7');
    expect(listener).toHaveBeenCalledTimes(1);
    window.removeEventListener('pharmacore:user-mismatch', listener);
    setActiveUserId(null);
  });

  it('omits the Authorization header when logged out', async () => {
    (fetch as any).mockResolvedValueOnce(jsonResponse(200, []));
    await apiRequest('/api/public');
    const [, opts] = (fetch as any).mock.calls[0];
    expect(opts.headers['Authorization']).toBeUndefined();
  });

  it('clears the token and emits pharmacore:unauthorized on 401', async () => {
    setStoredToken('expired');
    const listener = vi.fn();
    window.addEventListener('pharmacore:unauthorized', listener);
    (fetch as any).mockResolvedValueOnce(jsonResponse(401, { detail: 'Invalid authentication' }));

    await expect(apiRequest('/api/auth/me')).rejects.toThrow('Invalid authentication');

    expect(getStoredToken()).toBeNull();
    expect(listener).toHaveBeenCalledTimes(1);
    window.removeEventListener('pharmacore:unauthorized', listener);
  });

  it('throws the server detail string on errors', async () => {
    (fetch as any).mockResolvedValueOnce(jsonResponse(400, { detail: 'Not enough stock' }));
    await expect(apiRequest('/api/sales')).rejects.toThrow('Not enough stock');
  });

  it('turns a validation-list detail into readable text', async () => {
    (fetch as any).mockResolvedValueOnce(jsonResponse(422, { detail: [{ loc: ['qty'], msg: 'required' }] }));
    await expect(apiRequest('/api/sales')).rejects.toThrow('required');
  });

  it('falls back to an Arabic status message when the body is not JSON', async () => {
    (fetch as any).mockResolvedValueOnce(
      new Response('oops', { status: 500, headers: { 'content-type': 'text/plain' } })
    );
    await expect(apiRequest('/api/boom')).rejects.toThrow('السيرفر مش متاح');
  });
});

describe('stale 401 after a user switch', () => {
  it('ignores a 401 that answers a token which was replaced meanwhile', async () => {
    setStoredToken('old-token');
    const unauthorized = vi.fn();
    window.addEventListener('pharmacore:unauthorized', unauthorized);
    vi.stubGlobal('fetch', vi.fn(async () => {
      setStoredToken('new-token'); // the person switched while the request was in flight
      return jsonResponse(401, { detail: 'session_closed' });
    }));
    await expect(apiRequest('/api/sessions/current')).rejects.toThrow();
    expect(getStoredToken()).toBe('new-token');
    expect(unauthorized).not.toHaveBeenCalled();
    window.removeEventListener('pharmacore:unauthorized', unauthorized);
  });

  it('still logs out on a 401 for the current token', async () => {
    setStoredToken('same');
    vi.stubGlobal('fetch', vi.fn(async () => jsonResponse(401, { detail: 'Invalid authentication token.' })));
    await expect(apiRequest('/api/x')).rejects.toThrow();
    expect(getStoredToken()).toBeNull();
  });

  it('shows an Arabic message when the network is down', async () => {
    (fetch as any).mockRejectedValueOnce(new TypeError('fetch failed'));
    await expect(apiRequest('/api/x')).rejects.toThrow('مشكلة في الاتصال بالسيرفر');
  });

  it('falls back to an Arabic message on a 500 without detail', async () => {
    (fetch as any).mockResolvedValueOnce(jsonResponse(500, {}));
    await expect(apiRequest('/api/x')).rejects.toThrow('السيرفر مش متاح');
  });

  it('keeps the server detail when it exists', async () => {
    (fetch as any).mockResolvedValueOnce(jsonResponse(400, { detail: 'الكمية غير كافية' }));
    await expect(apiRequest('/api/x')).rejects.toThrow('الكمية غير كافية');
  });

  it('gives every POST a fresh Idempotency-Key, and keeps a caller-supplied key as it is', async () => {
    (fetch as any).mockImplementation(async () => jsonResponse(200, { ok: true }));
    await apiRequest('/api/finance/expenses', { method: 'POST', body: '{}' });
    await apiRequest('/api/finance/expenses', { method: 'POST', body: '{}' });
    await apiRequest('/api/shifts/5/cash-out', { method: 'POST', body: '{}', headers: { 'Idempotency-Key': 'mine' } });
    await apiRequest('/api/medicines', { method: 'POST', body: '{}' });
    await apiRequest('/api/purchases', { method: 'GET' });
    await apiRequest('/api/suppliers/7/returns', { method: 'POST', body: '{}' });
    const keys = (fetch as any).mock.calls.map((c: any[]) => c[1].headers['Idempotency-Key']);
    expect(keys[0]).toBeTruthy();
    expect(keys[1]).toBeTruthy();
    expect(keys[0]).not.toBe(keys[1]);
    expect(keys[2]).toBe('mine');
    expect(keys[3]).toBeTruthy(); // the server ignores it where it does not use one: one list, not two
    expect(keys[4]).toBeUndefined(); // reads are never keyed
    expect(keys[5]).toBeTruthy(); // returns to a supplier carry a key too
  });
});

describe('paged medicines', () => {
  beforeEach(() => {
    vi.stubGlobal('fetch', vi.fn());
  });

  it('exposes X-Total-Count through the meta argument', async () => {
    (fetch as any).mockResolvedValueOnce(
      new Response('[]', { status: 200, headers: { 'content-type': 'application/json', 'X-Total-Count': '1234' } })
    );
    const meta: { total?: number } = {};
    await apiRequest('/api/medicines?limit=100', {}, meta);
    expect(meta.total).toBe(1234);
  });

  it('keeps the message and code of a structured error detail', async () => {
    (fetch as any).mockResolvedValueOnce(jsonResponse(409, { detail: { code: 'file_changed', message: 'Preview it again.' } }));
    await expect(apiRequest('/api/catalog/import/catalog/apply', { method: 'POST', body: new FormData() })).rejects.toMatchObject({
      message: 'Preview it again.',
      code: 'file_changed',
    });
  });

  it('says the drawer problems in Arabic instead of showing the server sentence', async () => {
    (fetch as any).mockResolvedValueOnce(jsonResponse(409, { detail: { code: 'shift_ambiguous', message: 'More than one drawer is open in this branch.' } }));
    await expect(apiRequest('/api/sales')).rejects.toThrow(/أكتر من درج مفتوح/);
    (fetch as any).mockResolvedValueOnce(jsonResponse(409, { detail: { code: 'register_name_taken', message: 'A drawer called X already exists.' } }));
    await expect(apiRequest('/api/registers', { method: 'POST' })).rejects.toThrow(/في درج بنفس الاسم/);
    (fetch as any).mockResolvedValueOnce(jsonResponse(400, { detail: { code: 'register_required', message: 'This branch has more than one drawer.' } }));
    await expect(apiRequest('/api/shifts/open', { method: 'POST' })).rejects.toThrow(/اختار الدرج/);
  });

  it('a plain string detail still becomes the message, with no code', async () => {
    (fetch as any).mockResolvedValueOnce(jsonResponse(400, { detail: 'Bad input' }));
    const err: any = await apiRequest('/api/things').catch((e) => e);
    expect(err.message).toBe('Bad input');
    expect(err.code).toBeUndefined();
  });

  it('a LAN proxy failure shows the cashier-facing text, including the "may have been saved" warning', async () => {
    (fetch as any).mockResolvedValueOnce(
      jsonResponse(502, {
        code: 'server_unreachable',
        detail: 'تعذر الاتصال بخادم فارما كور (http://192.168.1.5:8000) / PharmaCore backend unreachable: socket hang up',
        error_ar:
          'تعذر الاتصال بخادم فارما كور — تحقق من تشغيل الخادم والشبكة. لو كانت عملية حفظ (بيع مثلا)، اتأكد إنها اتسجلت قبل ما تكررها.',
        error_en:
          'PharmaCore backend unreachable (http://192.168.1.5:8000): socket hang up. If this was a save (a sale for example), check that it was recorded before repeating it.',
        target: 'http://192.168.1.5:8000',
        maybe_recorded: true,
        retry_after: null,
      })
    );
    const err: any = await apiRequest('/api/sales', { method: 'POST', body: '{}' }).catch((e) => e);
    expect(err.message).toContain('اتأكد إنها اتسجلت');
    expect(err.message).not.toContain('192.168.1.5');
    expect(err.code).toBe('server_unreachable');
  });

  it('the same proxy failure reads in English when the person chose English', async () => {
    localStorage.setItem('pharmacore_lang', 'en');
    (fetch as any).mockResolvedValueOnce(
      jsonResponse(503, {
        code: 'server_offline',
        detail: 'server offline',
        error_ar: 'تعذر الاتصال بخادم فارما كور — تحقق من تشغيل الخادم والشبكة.',
        error_en: 'PharmaCore backend unreachable: server offline.',
        maybe_recorded: false,
      })
    );
    const err: any = await apiRequest('/api/sales', { method: 'POST', body: '{}' }).catch((e) => e);
    expect(err.message).toBe('PharmaCore backend unreachable: server offline.');
    expect(err.code).toBe('server_offline');
    localStorage.setItem('pharmacore_lang', 'ar');
  });

  it('fetchAllMedicines reads every page until a short one', async () => {
    const full = Array.from({ length: 500 }, (_, i) => ({ id: i }));
    (fetch as any)
      .mockResolvedValueOnce(jsonResponse(200, full))
      .mockResolvedValueOnce(jsonResponse(200, [{ id: 500 }]));
    const all = await fetchAllMedicines('branch_id=2');
    expect(all).toHaveLength(501);
    const urls = (fetch as any).mock.calls.map((c: any[]) => String(c[0]));
    expect(urls[0]).toContain('branch_id=2');
    expect(urls[0]).toContain('limit=500');
    expect(urls[0]).toContain('offset=0');
    expect(urls[1]).toContain('offset=500');
  });
});
