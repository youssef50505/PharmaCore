import http from 'node:http';
import type { AddressInfo } from 'node:net';
import { afterEach, describe, expect, it } from 'vitest';
import { buildTargets, discoverLanServers, MAX_BODY_BYTES, probeHealth, readHealth } from '../src/server/discovery';

const servers: http.Server[] = [];
afterEach(async () => {
  await Promise.all(servers.splice(0).map((s) => new Promise<void>((r) => { s.closeAllConnections?.(); s.close(() => r()); })));
});

async function serve(handler: http.RequestListener): Promise<string> {
  const s = http.createServer(handler);
  servers.push(s);
  await new Promise<void>((r) => s.listen(0, '127.0.0.1', r));
  return `http://127.0.0.1:${(s.address() as AddressInfo).port}`;
}

const GOOD = JSON.stringify({ status: 'ok', database: 'ok', system: 'PharmaCore v1.0.1', mode: 'pharmacy-management-v1' });

describe('readHealth', () => {
  it('accepts a healthy and a degraded PharmaCore server', () => {
    expect(readHealth(200, GOOD)).toEqual({ isPharmaCore: true, healthy: true, system: 'PharmaCore v1.0.1' });
    const degraded = JSON.stringify({ status: 'degraded', database: 'unreachable', system: 'PharmaCore v1.0.1' });
    expect(readHealth(503, degraded)).toMatchObject({ isPharmaCore: true, healthy: false });
  });
  it('rejects look-alikes', () => {
    expect(readHealth(200, '<html>router admin</html>').isPharmaCore).toBe(false);
    expect(readHealth(200, '[]').isPharmaCore).toBe(false);
    expect(readHealth(200, JSON.stringify({ system: 'NotPharmaCore' })).isPharmaCore).toBe(false);
    expect(readHealth(200, JSON.stringify({ system: 'MyPharmaCoreClone' })).isPharmaCore).toBe(false);
    expect(readHealth(404, GOOD).isPharmaCore).toBe(false);
    expect(readHealth(302, GOOD).isPharmaCore).toBe(false);
    expect(readHealth(200, JSON.stringify({ mode: 'pharmacy-management-v1' })).isPharmaCore).toBe(false);
  });
});

describe('probeHealth', () => {
  it('reads a normal answer', async () => {
    const url = await serve((_q, r) => r.end(GOOD));
    const res = await probeHealth(url, 2000);
    expect(res.status).toBe(200);
    expect(res.body).toBe(GOOD);
  });
  it('does not follow redirects', async () => {
    const target = await serve((_q, r) => r.end(GOOD));
    const url = await serve((_q, r) => { r.writeHead(302, { Location: target + '/api/health' }); r.end(); });
    const res = await probeHealth(url, 2000);
    expect(res.status).toBe(302);
    expect(readHealth(res.status, res.body).isPharmaCore).toBe(false);
  });
  it('stops reading an oversized answer', async () => {
    const url = await serve((_q, r) => r.end('x'.repeat(MAX_BODY_BYTES * 20)));
    const res = await probeHealth(url, 2000);
    expect(res.error).toBe('answer too large');
    expect(res.body).toBe('');
  });
  it('times out on a server that never answers', async () => {
    const url = await serve(() => undefined);
    const res = await probeHealth(url, 150);
    expect(res.status).toBe(0);
    expect(res.error).toBe('timed out');
  });
  it('refuses an unsafe URL without any request', async () => {
    const res = await probeHealth('http://169.254.169.254', 500);
    expect(res.status).toBe(0);
    expect(res.error).toContain('link-local');
  });
  it('reports a closed port', async () => {
    const res = await probeHealth('http://127.0.0.1:1', 500);
    expect(res.status).toBe(0);
  });
});

describe('buildTargets', () => {
  it('scans the own /24, skips the own address and the network/broadcast addresses', () => {
    const t = buildTargets([{ address: '192.168.1.20', netmask: '255.255.255.0' }], 8000);
    expect(t).toHaveLength(253);
    expect(t).not.toContain('http://192.168.1.20:8000');
    expect(t).not.toContain('http://192.168.1.0:8000');
    expect(t).not.toContain('http://192.168.1.255:8000');
    expect(t[0]).toBe('http://192.168.1.1:8000');
  });
  it('cuts a /16 down to the /24 around the terminal', () => {
    const t = buildTargets([{ address: '10.5.7.9', netmask: '255.255.0.0' }], 8000);
    expect(t).toHaveLength(253);
    expect(t.every((u) => u.startsWith('http://10.5.7.'))).toBe(true);
  });
  it('keeps the real size of a /26', () => {
    const t = buildTargets([{ address: '192.168.1.70', netmask: '255.255.255.192' }], 8000);
    expect(t).toHaveLength(61);
    expect(t[0]).toBe('http://192.168.1.65:8000');
  });
  it('de-duplicates two addresses on one network and honours the cap', () => {
    const nets = [{ address: '192.168.1.20', netmask: '255.255.255.0' }, { address: '192.168.1.21', netmask: '255.255.255.0' }];
    expect(buildTargets(nets, 8000)).toHaveLength(252);
    expect(buildTargets(nets, 8000, 10)).toHaveLength(10);
  });
});

describe('discoverLanServers', () => {
  it('finds PharmaCore servers, ignores other apps, lists healthy first', async () => {
    const degraded = await serve((_q, r) => { r.writeHead(503); r.end(JSON.stringify({ status: 'degraded', system: 'PharmaCore v1' })); });
    const other = await serve((_q, r) => r.end('<html>some router</html>'));
    const good = await serve((_q, r) => r.end(GOOD));
    const found = await discoverLanServers(8000, { hosts: [degraded, other, good] });
    expect(found.map((f) => f.url)).toEqual([good, degraded]);
    expect(found[0].healthy).toBe(true);
    expect(found[1].healthy).toBe(false);
  });
  it('lists one server once', async () => {
    const good = await serve((_q, r) => r.end(GOOD));
    expect(await discoverLanServers(8000, { hosts: [good, good + '/'] })).toHaveLength(1);
  });
  it('stops at the overall deadline even when every probe hangs', async () => {
    const started = Date.now();
    const found = await discoverLanServers(8000, {
      hosts: Array.from({ length: 50 }, (_, i) => `http://10.9.9.${i + 1}:8000`),
      concurrency: 2,
      deadlineMs: 600,
      probe: (_u, t) => new Promise((r) => setTimeout(() => r({ status: 0, latencyMs: t, body: '' }), t)),
    });
    expect(found).toEqual([]);
    expect(Date.now() - started).toBeLessThan(2500);
  });
  it('survives a probe that throws', async () => {
    const good = await serve((_q, r) => r.end(GOOD));
    const found = await discoverLanServers(8000, {
      hosts: ['http://10.1.1.1:8000', good],
      probe: async (u, t) => { if (u.includes('10.1.1.1')) throw new Error('boom'); return probeHealth(u, t); },
    });
    expect(found).toHaveLength(1);
  });
  it('returns nothing when the terminal has no private network', async () => {
    expect(await discoverLanServers(8000, { networks: [] })).toEqual([]);
  });
});

describe('readHealth version', () => {
  it('carries the version the server declares as its own field', () => {
    const body = JSON.stringify({ status: 'ok', database: 'ok', system: 'PharmaCore v2.0.11', version: '2.0.11' });
    expect(readHealth(200, body)).toMatchObject({ isPharmaCore: true, healthy: true, version: '2.0.11' });
  });
  it('a server that declares no version leaves it empty instead of parsing the sentence', () => {
    expect(readHealth(200, GOOD).version).toBeUndefined();
  });
  it('ignores a version that is not a plain string', () => {
    for (const bad of [3, null, {}, ['2.0.11'], '']) {
      const body = JSON.stringify({ status: 'ok', system: 'PharmaCore v2.0.11', version: bad });
      expect(readHealth(200, body).version).toBeUndefined();
    }
  });
});
