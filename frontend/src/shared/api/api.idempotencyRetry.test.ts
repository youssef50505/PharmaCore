import { beforeEach, describe, expect, it, vi } from 'vitest';
import { apiRequest } from '@/shared/api/api';
import { ERROR_MESSAGES } from '@/shared/api/errorMessages';

function json(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });
}
const ok = () => json(200, { ok: true });
const AR_IN_PROGRESS = 'الطلب ده بيتنفذ دلوقتي. استنى لحظة وجرّب تاني.';
const AR_REUSED = 'الطلب ده اتسجل قبل كده. راجع آخر بيعة أو دفعة قبل ما تعيد.';
const AR_UNKNOWN = 'المحاولة السابقة بالمفتاح ده لسه مش معروف إذا اتنفذت ولا لأ، وممكن تكون اتسجلت. راجع المستند قبل ما تبعت تاني.';
const inProgress = () => json(409, { detail: 'Another request is still running.', detail_ar: AR_IN_PROGRESS, code: 'idempotency_request_in_progress', request_id: 'rid-409' });
const reused = () => json(422, { detail: 'Key already used.', detail_ar: AR_REUSED, code: 'idempotency_key_reused', request_id: 'rid-422' });
const unknownOutcome = () => json(499, {
  detail: 'Outcome unknown.',
  detail_ar: AR_UNKNOWN,
  code: 'idempotency_outcome_unknown',
  request_id: 'rid-499',
  retry_path: '/api/suppliers/payments',
  retry_at: '2026-12-15T11:54:02.816434',
});

interface Sent {
  url: string;
  headers: Record<string, string>;
  body: string;
}

// Each call is recorded with a COPY of its headers: the wrapper reuses one headers object and rewrites the key on a
// resend, so reading mock.calls later would show the last key on every call.
const sent: Sent[] = [];
const answers: Array<() => Response> = [];

function keyOf(n: number): string | undefined {
  return Object.entries(sent[n].headers).find(([k]) => k.toLowerCase() === 'idempotency-key')?.[1];
}
function bodyOf(n: number): string {
  return sent[n].body;
}

beforeEach(() => {
  localStorage.setItem('pharmacore_lang', 'ar');
  sent.length = 0;
  answers.length = 0;
  vi.stubGlobal('fetch', vi.fn(async (url: string, init: any) => {
    sent.push({ url, headers: { ...(init?.headers ?? {}) }, body: String(init?.body ?? '') });
    const next = answers.shift();
    if (!next) throw new Error('unexpected extra request');
    return next();
  }));
});

describe('422 idempotency_key_reused: the first request already went through', () => {
  it('is never resent, not even once: a new key would record a second sale', async () => {
    answers.push(reused);

    const err: any = await apiRequest('/api/sales', { method: 'POST', headers: { 'Idempotency-Key': 'basket-1' }, body: '{"a":1}' }).catch((e) => e);

    expect(sent).toHaveLength(1);
    expect(keyOf(0)).toBe('basket-1');
    expect(bodyOf(0)).toBe('{"a":1}');
    expect(err.code).toBe('idempotency_key_reused');
    expect(err.recorded).toBe(true);
    expect(err.retry).toBeUndefined(); // no retry affordance: the move is "go look", not "send again"
    expect(err.message).toBe(AR_REUSED);
    expect(err.requestId).toBe('rid-422');
  });

  it('the sentence sends the person to what was recorded, and never promises a resend', async () => {
    answers.push(reused);
    const err: any = await apiRequest('/api/suppliers/payments', { method: 'POST', body: '{}' }).catch((e) => e);
    expect(err.message).not.toMatch(/بنبعته|هيبعت|إعادة إرسال/);
    expect(err.message).toContain('راجع');
  });
});

describe('409 idempotency_request_in_progress: the first request is still running', () => {
  it('is not resent, and tells the screen to retry with the same key', async () => {
    answers.push(inProgress);

    const err: any = await apiRequest('/api/suppliers/payments', { method: 'POST', body: '{}' }).catch((e) => e);

    expect(sent).toHaveLength(1); // no automatic repeat
    expect(err.status).toBe(409);
    expect(err.code).toBe('idempotency_request_in_progress');
    expect(err.retry).toBe('same-key');
    expect(err.message).toBe(AR_IN_PROGRESS);
    expect(err.requestId).toBe('rid-409');
  });
});

describe('499 idempotency_outcome_unknown: nobody knows whether it ran', () => {
  it('is not resent, and tells the screen a resend needs a new key', async () => {
    answers.push(unknownOutcome);

    const err: any = await apiRequest('/api/suppliers/payments', { method: 'POST', body: '{}' }).catch((e) => e);

    expect(sent).toHaveLength(1);
    expect(err.status).toBe(499);
    expect(err.code).toBe('idempotency_outcome_unknown');
    expect(err.retry).toBe('new-key');
    expect(err.message).toBe(AR_UNKNOWN);
    expect(err.requestId).toBe('rid-499');
    expect(err.retryPath).toBe('/api/suppliers/payments');
    expect(err.firstAttemptAt).toBe('2026-12-15T11:54:02.816434');
    // the trap: an unknown status must not fall through to "request failed (499)"
    expect(err.message).not.toContain('499');
  });
});

describe('the three refusals say three different things', () => {
  it('shows three different server sentences, and keeps no second copy on this side', () => {
    expect(new Set([AR_IN_PROGRESS, AR_REUSED, AR_UNKNOWN]).size).toBe(3);
    for (const code of ['idempotency_request_in_progress', 'idempotency_outcome_unknown', 'idempotency_key_reused']) {
      expect(ERROR_MESSAGES[code]).toBeUndefined(); // the server owns the text; a copy here would go stale
    }
  });
});
