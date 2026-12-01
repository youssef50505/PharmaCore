import { beforeEach, describe, expect, it, vi } from 'vitest';
import { apiRequest, clearEtags } from '@/shared/api/api';

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });

describe('If-Match from the version the screen last loaded', () => {
  let calls: { url: string; init: any }[];
  beforeEach(() => {
    clearEtags();
    calls = [];
    localStorage.setItem('pharmacore_token', 'tok');
  });
  const stub = (responses: Record<string, () => Response>) =>
    vi.stubGlobal('fetch', vi.fn((url: string, init: any) => {
      calls.push({ url, init });
      const key = `${init?.method || 'GET'} ${url}`;
      return Promise.resolve((responses[key] || (() => json(200, {})))());
    }));
  const sent = (i: number) => calls[i].init.headers['If-Match'];

  it('sends the tag of a user loaded in the list, and the new tag after a save', async () => {
    stub({
      'GET /api/users': () => json(200, [{ id: 5, etag: '"aaa"' }, { id: 6, etag: '"bbb"' }]),
      'PUT /api/users/5': () => json(200, { id: 5, etag: '"ccc"' }),
    });
    await apiRequest('/api/users');
    await apiRequest('/api/users/5', { method: 'PUT', body: '{}' });
    expect(sent(1)).toBe('"aaa"');
    await apiRequest('/api/users/5', { method: 'PUT', body: '{}' });
    expect(sent(2)).toBe('"ccc"');
    await apiRequest('/api/users/6', { method: 'PUT', body: '{}' });
    expect(sent(3)).toBe('"bbb"');
  });

  it('learns expense tags from the finance summary and uses them for PUT and DELETE', async () => {
    stub({ 'GET /api/finance/summary?days=30': () => json(200, { expenses: [{ id: 9, etag: '"e9"' }] }) });
    await apiRequest('/api/finance/summary?days=30');
    await apiRequest('/api/finance/expenses/9', { method: 'DELETE' });
    expect(sent(1)).toBe('"e9"');
  });

  it('sends nothing for a record it never loaded, and never touches GET or POST', async () => {
    stub({ 'GET /api/users': () => json(200, [{ id: 5, etag: '"aaa"' }]) });
    await apiRequest('/api/users');
    await apiRequest('/api/users/77', { method: 'PUT', body: '{}' });
    await apiRequest('/api/users', { method: 'POST', body: '{}' });
    expect(sent(1)).toBeUndefined();
    expect(sent(2)).toBeUndefined();
  });

  it('keeps an explicit If-Match header and forgets a deleted record', async () => {
    stub({ 'GET /api/users': () => json(200, [{ id: 5, etag: '"aaa"' }]) });
    await apiRequest('/api/users');
    await apiRequest('/api/users/5', { method: 'PUT', body: '{}', headers: { 'If-Match': '"mine"' } });
    expect(sent(1)).toBe('"mine"');
    await apiRequest('/api/users/5', { method: 'DELETE' });
    await apiRequest('/api/users/5', { method: 'DELETE' });
    expect(sent(3)).toBeUndefined();
  });

  it('keeps the old tag after a 412 so a stale screen cannot overwrite by retrying', async () => {
    stub({
      'GET /api/users': () => json(200, [{ id: 5, etag: '"aaa"' }]),
      'PUT /api/users/5': () => json(412, { detail: 'اتعدّل' }),
    });
    await apiRequest('/api/users');
    await expect(apiRequest('/api/users/5', { method: 'PUT', body: '{}' })).rejects.toThrow('اتعدّل');
    await expect(apiRequest('/api/users/5', { method: 'PUT', body: '{}' })).rejects.toThrow();
    expect(sent(2)).toBe('"aaa"');
  });

  it.each([
    ['medicines', '/api/medicines'],
    ['suppliers', '/api/suppliers'],
    ['customers', '/api/customers'],
    ['insurance companies', '/api/insurance/companies'],
  ])('learns %s tags from the list and sends them on PUT', async (_n, base) => {
    stub({ [`GET ${base}`]: () => json(200, [{ id: 3, etag: '"t3"' }]) });
    await apiRequest(base);
    await apiRequest(`${base}/3`, { method: 'PUT', body: '{}' });
    expect(sent(1)).toBe('"t3"');
  });
});
