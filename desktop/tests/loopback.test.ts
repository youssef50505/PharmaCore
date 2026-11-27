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
