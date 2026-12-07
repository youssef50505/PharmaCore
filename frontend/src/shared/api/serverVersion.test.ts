import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  CLIENT_VERSION,
  checkServerVersion,
  markGateChecking,
  resetGate,
  settleGate,
  versionBlockText,
  writeRefusal,
} from '@/shared/api/serverVersion';

function health(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });
}

function fetchReturning(res: Response | Error) {
  return vi.fn(() => (res instanceof Error ? Promise.reject(res) : Promise.resolve(res)));
}

beforeEach(() => resetGate());
afterEach(() => vi.unstubAllGlobals());

describe('checkServerVersion', () => {
  it('passes when the server reports the same build as this bundle', async () => {
    const v = await checkServerVersion(fetchReturning(health({ status: 'ok', version: CLIENT_VERSION })));
    expect(v).toEqual({ state: 'ok', client: CLIENT_VERSION, server: CLIENT_VERSION });
  });

  it('refuses another build and names both numbers', async () => {
    const v = await checkServerVersion(fetchReturning(health({ status: 'ok', version: '9.9.9' })));
    expect(v.state).toBe('mismatch');
    const text = versionBlockText(v);
    expect(text.ar).toContain(CLIENT_VERSION);
    expect(text.ar).toContain('9.9.9');
    expect(text.en).toContain(CLIENT_VERSION);
    expect(text.en).toContain('9.9.9');
  });

  it('refuses a server that does not say which build it is', async () => {
    const v = await checkServerVersion(fetchReturning(health({ status: 'ok', database: 'ok' })));
    expect(v).toEqual({ state: 'mismatch', client: CLIENT_VERSION, server: null });
    const text = versionBlockText(v);
    expect(text.ar).toContain(CLIENT_VERSION);
    expect(text.ar).toContain('مش بيقول إصداره');
  });

  it('compares the version even when the database is down: the build is known in the 503 too', async () => {
    const v = await checkServerVersion(fetchReturning(health({ status: 'degraded', version: CLIENT_VERSION }, 503)));
    expect(v.state).toBe('ok');
  });

  it('says the server is unreachable, which is a different answer from a different build', async () => {
    const v = await checkServerVersion(fetchReturning(new Error('network down')));
    expect(v.state).toBe('unreachable');
    const unreachable = versionBlockText(v);
    const mismatch = versionBlockText({ state: 'mismatch', client: CLIENT_VERSION, server: '9.9.9' });
    expect(unreachable.ar).not.toBe(mismatch.ar);
    expect(unreachable.ar).toContain('مش قادر أوصل');
  });
});

describe('the write gate', () => {
  it('allows writes before the check starts (a screen rendered outside the app shell)', () => {
    expect(writeRefusal()).toBeNull();
  });

  it('refuses a write while the check is still running', () => {
    markGateChecking();
    expect(writeRefusal()?.ar).toContain('لسه بنتأكد');
  });

  it('allows writes once the builds match, and refuses them once they do not', () => {
    settleGate({ state: 'ok', client: CLIENT_VERSION, server: CLIENT_VERSION });
    expect(writeRefusal()).toBeNull();
    settleGate({ state: 'mismatch', client: CLIENT_VERSION, server: '9.9.9' });
    expect(writeRefusal()?.ar).toContain('9.9.9');
  });
});
