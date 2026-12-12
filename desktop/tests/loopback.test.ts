import fs from 'node:fs';
import http from 'node:http';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';
import { afterEach, describe, expect, it } from 'vitest';
import { LoopbackServer } from '../src/server/loopback';

const tempDirs: string[] = [];
const cleanups: Array<() => Promise<void>> = [];

function makeFrontendFixture(): string {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'pharmacore-spa-'));
  tempDirs.push(dir);
  fs.mkdirSync(path.join(dir, 'assets'), { recursive: true });
  fs.writeFileSync(path.join(dir, 'index.html'), '<!doctype html><html><body>PharmaCore SPA</body></html>', 'utf-8');
  fs.writeFileSync(path.join(dir, 'assets', 'app.js'), 'console.log("pharmacore");', 'utf-8');
  fs.writeFileSync(path.join(dir, 'assets', 'style.css'), 'body{color:#0f766e}', 'utf-8');
  return dir;
}

function httpGet(url: string): Promise<{ status: number; headers: http.IncomingHttpHeaders; body: string }> {
  return new Promise((resolve, reject) => {
    http
      .get(url, (res) => {
        let body = '';
        res.on('data', (chunk) => {
          body += String(chunk);
        });
        res.on('end', () => {
          resolve({ status: res.statusCode ?? 0, headers: res.headers, body });
        });
      })
      .on('error', reject);
  });
}

function httpGetRawPath(
  port: number,
  rawPath: string
): Promise<{ status: number; headers: http.IncomingHttpHeaders; body: string }> {
  return new Promise((resolve, reject) => {
    const req = http.request({ host: '127.0.0.1', port, path: rawPath, method: 'GET' }, (res) => {
      let body = '';
      res.on('data', (chunk) => {
        body += String(chunk);
      });
      res.on('end', () => {
        resolve({ status: res.statusCode ?? 0, headers: res.headers, body });
      });
    });
    req.on('error', reject);
    req.end();
  });
}

afterEach(async () => {
  while (cleanups.length > 0) {
    const fn = cleanups.pop()!;
    await fn();
  }
  while (tempDirs.length > 0) {
    const dir = tempDirs.pop()!;
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

describe('LoopbackServer', () => {
  it('serves static SPA assets, MIME types, SPA fallback, and blocks path traversal', async () => {
    const distDir = makeFrontendFixture();
    const loopback = new LoopbackServer({
      frontendDist: distDir,
      getApiTarget: () => 'http://127.0.0.1:1',
      preferredPort: 0,
    });
    const port = await loopback.start();
    cleanups.push(() => loopback.stop());

    const indexRes = await httpGet(`http://127.0.0.1:${port}/`);
    expect(indexRes.status).toBe(200);
    expect(indexRes.headers['content-type']).toContain('text/html');
    expect(indexRes.body).toContain('PharmaCore SPA');

    const jsRes = await httpGet(`http://127.0.0.1:${port}/assets/app.js`);
    expect(jsRes.status).toBe(200);
    expect(jsRes.headers['content-type']).toContain('application/javascript');

    const cssRes = await httpGet(`http://127.0.0.1:${port}/assets/style.css`);
    expect(cssRes.status).toBe(200);
    expect(cssRes.headers['content-type']).toContain('text/css');

    const spaRoute = await httpGet(`http://127.0.0.1:${port}/pos/sale/42`);
    expect(spaRoute.status).toBe(200);
    expect(spaRoute.body).toContain('PharmaCore SPA');

    const parentSecret = path.join(path.dirname(distDir), 'outside-secret.txt');
    fs.writeFileSync(parentSecret, 'TOP_SECRET', 'utf-8');
    cleanups.push(async () => {
      fs.rmSync(parentSecret, { force: true });
    });

    const traversalEncoded = await httpGetRawPath(port, '/%2e%2e/outside-secret.txt');
    expect(traversalEncoded.status).toBe(403);
    expect(traversalEncoded.body).not.toContain('TOP_SECRET');

    const traversalLiteral = await httpGetRawPath(port, '/../outside-secret.txt');
    expect(traversalLiteral.status).toBe(403);
    expect(traversalLiteral.body).not.toContain('TOP_SECRET');
  });

  it('proxies /api/* and /openapi.json to active backend and returns bilingual 502 JSON when offline', async () => {
    const distDir = makeFrontendFixture();

    const mockApi = http.createServer((req, res) => {
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({ ok: true, path: req.url, system: 'PharmaCore v1.0.1' }));
    });
    await new Promise<void>((resolve) => mockApi.listen(0, '127.0.0.1', () => resolve()));
    const apiPort = (mockApi.address() as net.AddressInfo).port;
    cleanups.push(() => new Promise<void>((resolve) => mockApi.close(() => resolve())));

    let currentTarget = `http://127.0.0.1:${apiPort}`;
    const loopback = new LoopbackServer({
      frontendDist: distDir,
      getApiTarget: () => currentTarget,
      preferredPort: 0,
    });
    const port = await loopback.start();
    cleanups.push(() => loopback.stop());

    const healthRes = await httpGet(`http://127.0.0.1:${port}/api/health`);
    expect(healthRes.status).toBe(200);
    expect(JSON.parse(healthRes.body)).toMatchObject({ ok: true, path: '/api/health' });

    const openApiRes = await httpGet(`http://127.0.0.1:${port}/openapi.json`);
    expect(openApiRes.status).toBe(200);

    // Point to closed port to verify clean bilingual 502 error
    const unusedServer = net.createServer();
    await new Promise<void>((resolve) => unusedServer.listen(0, '127.0.0.1', () => resolve()));
    const closedPort = (unusedServer.address() as net.AddressInfo).port;
    await new Promise<void>((resolve) => unusedServer.close(() => resolve()));

    currentTarget = `http://127.0.0.1:${closedPort}`;
    const errRes = await httpGet(`http://127.0.0.1:${port}/api/health`);
    expect(errRes.status).toBe(502);
    const errJson = JSON.parse(errRes.body) as Record<string, string>;
    expect(errJson.error_ar).toContain('تعذر الاتصال');
    expect(errJson.error_en).toContain('unreachable');
  });

  it('cleanly falls back to an ephemeral port when preferred port is EADDRINUSE', async () => {
    const distDir = makeFrontendFixture();

    // Occupy a local port first
    const blocker = net.createServer();
    await new Promise<void>((resolve) => blocker.listen(0, '127.0.0.1', () => resolve()));
    const occupiedPort = (blocker.address() as net.AddressInfo).port;
    cleanups.push(() => new Promise<void>((resolve) => blocker.close(() => resolve())));

    const loopback = new LoopbackServer({
      frontendDist: distDir,
      getApiTarget: () => 'http://127.0.0.1:18420',
      preferredPort: occupiedPort,
    });

    const actualPort = await loopback.start();
    cleanups.push(() => loopback.stop());

    expect(actualPort).toBeGreaterThan(0);
    expect(actualPort).not.toBe(occupiedPort);

    const res = await httpGet(`http://127.0.0.1:${actualPort}/`);
    expect(res.status).toBe(200);
    expect(res.body).toContain('PharmaCore SPA');
  });
});


function httpPost(url: string): Promise<{ status: number; body: string }> {
  return new Promise((resolve, reject) => {
    const target = new URL(url);
    const req = http.request(
      { host: target.hostname, port: target.port, path: target.pathname + target.search, method: 'POST', headers: { 'Content-Type': 'application/json' } },
      (res) => {
        let body = '';
        res.on('data', (chunk) => {
          body += String(chunk);
        });
        res.on('end', () => resolve({ status: res.statusCode ?? 0, body }));
      }
    );
    req.on('error', reject);
    req.end(JSON.stringify({}));
  });
}

// A terminal on another `major.minor` must not sell. The refusal sits at the one place every cashier write passes
// through, so settings, reports and support stay open in a shop that is otherwise working.
describe('LoopbackServer version refusal', () => {
  const stubMonitor = (state: string, detail = '', versionVerdict = 'mismatch') => ({
    snapshot: () => ({ state, detail, serverVersion: '2.1.0', clientVersion: '2.0.10', versionVerdict }),
    reportSuccess: () => {},
    reportFailure: () => {},
    start: () => {},
    stop: () => {},
  });

  // #2440: `unknown` - a server that declares no version - is a pass today, on purpose: the shipped v2.0.10 server
  // answers without `version`, so refusing on it would stop every terminal in the country. The refusal above is keyed
  // on `version_mismatch` alone. When #2440 flips `unknown` to a refusal, this test changes with that decision - it
  // exists so the flip cannot happen by accident.
  it('lets a till write through while the server declares no version', async () => {
    const distDir = makeFrontendFixture();
    const seen: string[] = [];
    const mockApi = http.createServer((req, res) => {
      seen.push(req.url || '');
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({ ok: true, path: req.url }));
    });
    await new Promise<void>((resolve) => mockApi.listen(0, '127.0.0.1', () => resolve()));
    const apiPort = (mockApi.address() as net.AddressInfo).port;
    cleanups.push(() => new Promise<void>((resolve) => mockApi.close(() => resolve())));

    const loopback = new LoopbackServer({
      frontendDist: distDir,
      getApiTarget: () => `http://127.0.0.1:${apiPort}`,
      preferredPort: 0,
      monitor: stubMonitor('version_note', 'السيرفر مابيرجّعش رقم إصدار', 'unknown') as never,
    });
    const port = await loopback.start();
    cleanups.push(() => loopback.stop());

    const sale = await httpPost(`http://127.0.0.1:${port}/api/sales`);
    expect(sale.status).toBe(200);
    expect(seen).toContain('/api/sales');
  });

  it('refuses a sale with 409 and the Arabic sentence, and still forwards a read', async () => {
    const distDir = makeFrontendFixture();
    const mockApi = http.createServer((req, res) => {
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({ ok: true, path: req.url }));
    });
    await new Promise<void>((resolve) => mockApi.listen(0, '127.0.0.1', () => resolve()));
    const apiPort = (mockApi.address() as net.AddressInfo).port;
    cleanups.push(() => new Promise<void>((resolve) => mockApi.close(() => resolve())));

    const detail = 'السيرفر على إصدار 2.1.0 والبرنامج على إصدار 2.0.10. حدّث البرنامج أو كلّم مسؤول النظام.';
    const loopback = new LoopbackServer({
      frontendDist: distDir,
      getApiTarget: () => `http://127.0.0.1:${apiPort}`,
      preferredPort: 0,
      monitor: stubMonitor('version_mismatch', detail) as never,
    });
    const port = await loopback.start();
    cleanups.push(() => loopback.stop());

    const sale = await httpPost(`http://127.0.0.1:${port}/api/sales`);
    expect(sale.status).toBe(409);
    const body = JSON.parse(sale.body) as Record<string, string | boolean>;
    expect(body.code).toBe('client_version_mismatch');
    expect(body.detail).toBe(detail);
    expect(body.detail_ar).toBe(detail);
    expect(body.maybe_recorded).toBe(false);

    const ret = await httpPost(`http://127.0.0.1:${port}/api/returns`);
    expect(ret.status).toBe(409);

    // everything else still reaches the server: settings, reports, support
    const read = await httpGet(`http://127.0.0.1:${port}/api/medicines?branch_id=1`);
    expect(read.status).toBe(200);
    expect(JSON.parse(read.body)).toMatchObject({ ok: true });
  });

  it('refuses the money the till gives back too: a return against an invoice, a refund, a handover and a customer payment', async () => {
    const distDir = makeFrontendFixture();
    const seen: string[] = [];
    const mockApi = http.createServer((req, res) => {
      seen.push(req.url || '');
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({ ok: true, path: req.url }));
    });
    await new Promise<void>((resolve) => mockApi.listen(0, '127.0.0.1', () => resolve()));
    const apiPort = (mockApi.address() as net.AddressInfo).port;
    cleanups.push(() => new Promise<void>((resolve) => mockApi.close(() => resolve())));

    const detail = 'السيرفر على إصدار 2.1.0 والبرنامج على إصدار 2.0.10. حدّث البرنامج عشان تقدر تبيع، أو كلّم مسؤول النظام.';
    const loopback = new LoopbackServer({
      frontendDist: distDir,
      getApiTarget: () => `http://127.0.0.1:${apiPort}`,
      preferredPort: 0,
      monitor: stubMonitor('version_mismatch', detail) as never,
    });
    const port = await loopback.start();
    cleanups.push(() => loopback.stop());

    // every path the till actually uses to take money back, plus the drawer's cash handover and a payment on an
    // account: the two-entry list this replaces (`/api/sales`, `/api/returns`) let all of these through to a server
    // on another major.minor, so a pharmacy that could not sell could still refund
    const moneyOut = ['/api/sales/9/returns', '/api/sales/9/refund', '/api/sales/9/delivery/remit', '/api/customers/4/payments'];
    for (const p of moneyOut) {
      const r = await httpPost(`http://127.0.0.1:${port}${p}`);
      expect(r.status, p).toBe(409);
      const body = JSON.parse(r.body) as Record<string, string>;
      expect(body.code, p).toBe('client_version_mismatch');
      // money the other way is told so: "update so you can sell" is the wrong sentence for a customer asking for
      // their money back
      expect(body.detail_ar, p).toContain('مرتجع');
    }
    expect(seen).toEqual([]); // not one of them reached the server

    // the sale itself keeps the shell's own stored sentence, unchanged
    const sale = await httpPost(`http://127.0.0.1:${port}/api/sales`);
    expect(JSON.parse(sale.body).detail).toBe(detail);
    expect(seen).toEqual([]);
  });

  it('forwards the sale when the builds are compatible', async () => {
    const distDir = makeFrontendFixture();
    const mockApi = http.createServer((req, res) => {
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({ ok: true, path: req.url }));
    });
    await new Promise<void>((resolve) => mockApi.listen(0, '127.0.0.1', () => resolve()));
    const apiPort = (mockApi.address() as net.AddressInfo).port;
    cleanups.push(() => new Promise<void>((resolve) => mockApi.close(() => resolve())));

    const loopback = new LoopbackServer({
      frontendDist: distDir,
      getApiTarget: () => `http://127.0.0.1:${apiPort}`,
      preferredPort: 0,
      monitor: stubMonitor('online') as never,
    });
    const port = await loopback.start();
    cleanups.push(() => loopback.stop());

    const sale = await httpPost(`http://127.0.0.1:${port}/api/sales`);
    expect(sale.status).toBe(200);
  });
});
