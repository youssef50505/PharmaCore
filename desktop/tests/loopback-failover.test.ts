import fs from 'node:fs';
import http from 'node:http';
import type { AddressInfo } from 'node:net';
import os from 'node:os';
import path from 'node:path';
import { afterEach, describe, expect, it } from 'vitest';
import { LoopbackServer, SERVER_STATE_PATH, type ProxyMonitor } from '../src/server/loopback';
import type { ServerSnapshot, ServerState } from '../src/server/serverMonitor';

const closers: Array<() => Promise<void>> = [];
afterEach(async () => {
  while (closers.length) await closers.pop()!();
});

async function upstream(handler: http.RequestListener): Promise<{ url: string; port: number; hits: () => number }> {
  let hits = 0;
  const s = http.createServer((q, r) => { hits += 1; handler(q, r); });
  await new Promise<void>((r) => s.listen(0, '127.0.0.1', r));
  closers.push(() => new Promise<void>((r) => { s.closeAllConnections?.(); s.close(() => r()); }));
  const port = (s.address() as AddressInfo).port;
  return { url: `http://127.0.0.1:${port}`, port, hits: () => hits };
}

function fakeMonitor(state: ServerState = 'online') {
  const log = { failures: [] as string[], successes: 0 };
  const monitor: ProxyMonitor & { state: ServerState } = {
    state,
    snapshot: () => ({ state: monitor.state, since: 1, lastOkAt: 1, lastCheckAt: 1, consecutiveFailures: 0, latencyMs: 3, detail: 'x', target: 't' }) as ServerSnapshot,
    reportFailure: (d) => log.failures.push(d),
    reportSuccess: () => { log.successes += 1; },
  };
  return { monitor, log };
}

async function proxy(getTarget: () => string, monitor?: ProxyMonitor, extra: { proxyTimeoutMs?: number } = {}) {
  const dist = fs.mkdtempSync(path.join(os.tmpdir(), 'pc-fo-'));
  fs.writeFileSync(path.join(dist, 'index.html'), '<html></html>');
  const lb = new LoopbackServer({ frontendDist: dist, getApiTarget: getTarget, preferredPort: 0, monitor, retryDelayMs: 10, ...extra });
  await lb.start();
  closers.push(() => lb.stop());
  return lb;
}

function call(lb: LoopbackServer, method: string, p: string, body?: string, signal?: AbortSignal): Promise<{ status: number; headers: http.IncomingHttpHeaders; json: any }> {
  return new Promise((resolve, reject) => {
    const req = http.request({ host: '127.0.0.1', port: lb.port, path: p, method, headers: body ? { 'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(body) } : {}, signal }, (res) => {
      let data = '';
      res.on('data', (c) => (data += c));
      res.on('end', () => { let json: any = null; try { json = JSON.parse(data); } catch { /* not json */ } resolve({ status: res.statusCode ?? 0, headers: res.headers, json }); });
    });
    req.on('error', reject);
    if (body) req.write(body);
    req.end();
  });
}

describe('LAN proxy failover', () => {
  it('serves the monitor state at /_pharmacore/server-state', async () => {
    const { monitor } = fakeMonitor('degraded');
    const lb = await proxy(() => 'http://127.0.0.1:9', monitor);
    const r = await call(lb, 'GET', SERVER_STATE_PATH);
    expect(r.status).toBe(200);
    expect(r.json.state).toBe('degraded');
    expect(r.headers['cache-control']).toBe('no-store');
  });

  it('fails fast with a bilingual 503 while the server is known to be offline, but lets /api/health through', async () => {
    const up = await upstream((_q, r) => r.end(JSON.stringify({ system: 'PharmaCore', status: 'ok' })));
    const { monitor } = fakeMonitor('offline');
    const lb = await proxy(() => up.url, monitor);
    const started = Date.now();
    const sale = await call(lb, 'POST', '/api/sales', '{}');
    expect(Date.now() - started).toBeLessThan(500);
    expect(sale.status).toBe(503);
    expect(sale.json.code).toBe('server_offline');
    expect(sale.json.maybe_recorded).toBe(false);
    expect(sale.headers['retry-after']).toBe('3');
    expect(sale.json.error_ar).toBeTruthy();
    expect(up.hits()).toBe(0);
    const health = await call(lb, 'GET', '/api/health');
    expect(health.status).toBe(200);
    expect(up.hits()).toBe(1);
  });

  it('a refused connection on a write says nothing was recorded; the monitor is told', async () => {
    const { monitor, log } = fakeMonitor('online');
    const lb = await proxy(() => 'http://127.0.0.1:1', monitor);
    const r = await call(lb, 'POST', '/api/sales', '{"x":1}');
    expect(r.status).toBe(502);
    expect(r.json.code).toBe('server_unreachable');
    expect(r.json.maybe_recorded).toBe(false);
    expect(log.failures).toHaveLength(1);
  });

  it('a connection reset in the middle of a write warns that it may have been recorded and is not retried', async () => {
    const up = await upstream((q) => { q.socket.destroy(); });
    const { monitor, log } = fakeMonitor('online');
    const lb = await proxy(() => up.url, monitor);
    const r = await call(lb, 'POST', '/api/sales', '{"x":1}');
    expect(r.status).toBe(502);
    expect(r.json.maybe_recorded).toBe(true);
    expect(r.json.error_en).toContain('check that it was recorded');
    expect(up.hits()).toBe(1);
    expect(log.failures).toHaveLength(1);
  });

  it('retries a read once when the first attempt dies before any answer', async () => {
    let n = 0;
    const up = await upstream((q, r) => { n += 1; if (n === 1) { q.socket.destroy(); return; } r.writeHead(200, { 'Content-Type': 'application/json' }); r.end('{"ok":true}'); });
    const { monitor, log } = fakeMonitor('online');
    const lb = await proxy(() => up.url, monitor);
    const r = await call(lb, 'GET', '/api/medicines');
    expect(r.status).toBe(200);
    expect(r.json).toEqual({ ok: true });
    expect(up.hits()).toBe(2);
    expect(log.failures).toHaveLength(0);
    expect(log.successes).toBe(1);
  });

  it('gives up on a read after the second failure', async () => {
    const up = await upstream((q) => { q.socket.destroy(); });
    const lb = await proxy(() => up.url, fakeMonitor().monitor);
    const r = await call(lb, 'GET', '/api/medicines');
    expect(r.status).toBe(502);
    expect(up.hits()).toBe(2);
  });

  it('answers 504 when the server accepts but never answers', async () => {
    const up = await upstream(() => undefined);
    const lb = await proxy(() => up.url, fakeMonitor().monitor, { proxyTimeoutMs: 1000 });
    const r = await call(lb, 'POST', '/api/sales', '{}');
    expect(r.status).toBe(504);
    expect(r.json.code).toBe('server_timeout');
    expect(r.json.maybe_recorded).toBe(true);
  }, 10000);

  it('passes the real 503 of a server whose database is down through unchanged', async () => {
    const up = await upstream((_q, r) => { r.writeHead(503, { 'Content-Type': 'application/json', 'Retry-After': '5' }); r.end('{"code":"database_unavailable"}'); });
    const lb = await proxy(() => up.url, fakeMonitor().monitor);
    const r = await call(lb, 'GET', '/api/medicines');
    expect(r.status).toBe(503);
    expect(r.headers['retry-after']).toBe('5');
    expect(r.json.code).toBe('database_unavailable');
    expect(up.hits()).toBe(1);
  });

  it('stops the upstream request when the terminal gives up', async () => {
    let upstreamClosed = false;
    const up = await upstream((q) => { q.on('close', () => { upstreamClosed = true; }); });
    const lb = await proxy(() => up.url, fakeMonitor().monitor);
    const ac = new AbortController();
    const pending = call(lb, 'GET', '/api/reports', undefined, ac.signal).catch(() => 'aborted');
    await new Promise((r) => setTimeout(r, 150));
    ac.abort();
    expect(await pending).toBe('aborted');
    await new Promise((r) => setTimeout(r, 200));
    expect(upstreamClosed).toBe(true);
  });

  it('refuses an unsafe configured target before any request', async () => {
    const lb = await proxy(() => 'http://169.254.169.254', fakeMonitor().monitor);
    const r = await call(lb, 'GET', '/api/medicines');
    expect(r.status).toBe(502);
    expect(r.json.error_en).toContain('Invalid backend server URL');
  });
});
