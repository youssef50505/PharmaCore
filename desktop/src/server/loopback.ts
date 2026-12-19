import fs from 'node:fs';
import http from 'node:http';
import https from 'node:https';
import path from 'node:path';
import { URL } from 'node:url';
import { APP_CSP } from '../security/csp';
import { parseServerUrl } from './serverUrl';
import type { ServerSnapshot } from './serverMonitor';
import { versionMismatchMessage } from './versionGate';

export const MIME_TYPES: Record<string, string> = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'application/javascript; charset=utf-8',
  '.mjs': 'application/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.gif': 'image/gif',
  '.webp': 'image/webp',
  '.woff': 'font/woff',
  '.woff2': 'font/woff2',
  '.ttf': 'font/ttf',
  '.eot': 'application/vnd.ms-fontobject',
  '.ico': 'image/x-icon',
  '.map': 'application/json; charset=utf-8',
  '.wasm': 'application/wasm',
};

export interface LoopbackServerOptions {
  frontendDist: string;
  getApiTarget: () => string;
  preferredPort?: number;
  host?: string;
  onError?: (err: Error) => void;
  /** LAN failover: the proxy fails fast while the server is known to be down and reports what live traffic sees. */
  monitor?: ProxyMonitor;
  /** How long the LAN server may take to start answering a proxied request. */
  proxyTimeoutMs?: number;
  /** Delay before the one automatic retry of a read that failed before any answer (tests shorten it). */
  retryDelayMs?: number;
}

export interface ProxyMonitor {
  snapshot(): ServerSnapshot;
  reportFailure(detail: string): void;
  reportSuccess(): void;
}

export const SERVER_STATE_PATH = '/_pharmacore/server-state';
const RETRYABLE_METHODS = new Set(['GET', 'HEAD']);
// the connection never got established: nothing can have been recorded by the server
const NEVER_SENT_CODES = new Set(['ECONNREFUSED', 'ENOTFOUND', 'EHOSTUNREACH', 'ENETUNREACH', 'EAI_AGAIN']);
const HOP_BY_HOP = ['connection', 'keep-alive', 'proxy-authenticate', 'proxy-authorization', 'te', 'trailer', 'transfer-encoding', 'upgrade'];

function isProxyRoute(reqUrl: string): boolean {
  const pathname = reqUrl.split('?')[0];
  return (
    pathname === '/api' ||
    pathname.startsWith('/api/') ||
    pathname === '/openapi.json' ||
    pathname === '/docs' ||
    pathname.startsWith('/docs/') ||
    pathname === '/redoc'
  );
}

interface ProxyFailure {
  status: 502 | 503 | 504;
  target: string;
  reason: string;
  /** code the terminal UI reacts to */
  code: 'server_unreachable' | 'server_offline' | 'server_timeout';
  /** false = the request never reached the server, true = it may have been processed before the link broke */
  maybeRecorded: boolean;
  retryAfterSeconds?: number;
}

function writeProxyError(res: http.ServerResponse, f: ProxyFailure): void {
  if (res.headersSent) {
    res.end();
    return;
  }
  const headers: Record<string, string> = { 'Content-Type': 'application/json; charset=utf-8' };
  if (f.retryAfterSeconds) headers['Retry-After'] = String(f.retryAfterSeconds);
  res.writeHead(f.status, headers);
  const warnAr = f.maybeRecorded ? ' لو كانت عملية حفظ (بيع مثلا)، اتأكد إنها اتسجلت قبل ما تكررها.' : '';
  const warnEn = f.maybeRecorded ? ' If this was a save (a sale for example), check that it was recorded before repeating it.' : '';
  res.end(
    JSON.stringify({
      code: f.code,
      detail: `تعذر الاتصال بخادم فارما كور (${f.target}) / PharmaCore backend unreachable: ${f.reason}`,
      error_ar: `تعذر الاتصال بخادم فارما كور — تحقق من تشغيل الخادم والشبكة.${warnAr}`,
      error_en: `PharmaCore backend unreachable (${f.target}): ${f.reason}.${warnEn}`,
      target: f.target,
      maybe_recorded: f.maybeRecorded,
      retry_after: f.retryAfterSeconds ?? null,
    })
  );
}

/**
 * The cashier's own money writes: the sale, the till's own return document, the return against an invoice, the
 * whole-invoice refund, the driver's cash handover, and a payment taken on a customer's account.
 *
 * A path list of two entries (`/api/sales`, `/api/returns`) missed the routes the till actually uses to give money
 * back: the return screen posts `/api/sales/{id}/returns` and a refund posts `/api/sales/{id}/refund`. So on a build
 * the server had moved past, selling was refused and a refund went through - money out of the drawer, recorded by the
 * side of the pair that had not been updated. The gate belongs on every document that moves money or stock at the
 * counter, in either direction.
 *
 * Everything else stays reachable on an incompatible build: settings, reports, the catalogue, support.
 */
const TILL_WRITE_PATHS = [
  /^\/api\/sales$/,
  /^\/api\/returns$/,
  /^\/api\/sales\/\d+\/returns$/,
  /^\/api\/sales\/\d+\/refund$/,
  /^\/api\/sales\/\d+\/delivery\/remit$/,
  /^\/api\/customers\/\d+\/payments$/,
];

function isTillWrite(pathname: string, method: string | undefined): boolean {
  if ((method ?? 'GET').toUpperCase() !== 'POST') return false;
  return TILL_WRITE_PATHS.some((pattern) => pattern.test(pathname));
}

/** A sale is what the gate was written for; a return or a refund is money the other way and says so. */
function isSaleWrite(pathname: string): boolean {
  return pathname === '/api/sales';
}

/**
 * 409, not 422: nothing about this request is wrong, and retrying it after the update is the right move. The
 * Arabic sentence is the shell's own (`versionGate.versionMismatchMessage`), so the counter reads one wording.
 */
function writeVersionRefusal(res: http.ServerResponse, detail: string): void {
  if (res.headersSent) {
    res.end();
    return;
  }
  res.writeHead(409, { 'Content-Type': 'application/json; charset=utf-8' });
  res.end(JSON.stringify({ code: 'client_version_mismatch', detail, detail_ar: detail, error_ar: detail, maybe_recorded: false }));
}

function tryListen(server: http.Server, port: number, host: string): Promise<number> {
  return new Promise((resolve, reject) => {
    const onError = (err: NodeJS.ErrnoException) => {
      server.off('listening', onListening);
      reject(err);
    };
    const onListening = () => {
      server.off('error', onError);
      const addr = server.address();
      resolve(typeof addr === 'object' && addr ? addr.port : port);
    };

    server.once('error', onError);
    server.once('listening', onListening);
    server.listen(port, host);
  });
}

export class LoopbackServer {
  private readonly frontendRoot: string;
  private readonly getApiTarget: () => string;
  private readonly preferredPort: number;
  private readonly host: string;
  private readonly onError?: (err: Error) => void;
  private readonly monitor?: ProxyMonitor;
  private readonly proxyTimeoutMs: number;
  private readonly retryDelayMs: number;
  // Keep-alive towards the LAN server: one TCP/handshake per terminal instead of one per request.
  private readonly agent = new http.Agent({ keepAlive: true, maxSockets: 64 });
  private readonly httpsAgent = new https.Agent({ keepAlive: true, maxSockets: 64 });
  private server: http.Server | null = null;
  private boundPort = 0;

  constructor(options: LoopbackServerOptions) {
    this.frontendRoot = path.resolve(options.frontendDist);
    this.getApiTarget = options.getApiTarget;
    this.preferredPort = options.preferredPort ?? 18421;
    this.host = options.host ?? '127.0.0.1';
    this.onError = options.onError;
    this.monitor = options.monitor;
    this.proxyTimeoutMs = Math.max(1000, options.proxyTimeoutMs ?? 60000);
    this.retryDelayMs = Math.max(0, options.retryDelayMs ?? 300);
  }

  get port(): number {
    return this.boundPort;
  }

  get url(): string {
    return this.boundPort > 0 ? `http://${this.host}:${this.boundPort}` : '';
  }

  async start(): Promise<number> {
    if (this.server && this.boundPort > 0) {
      return this.boundPort;
    }

    const server = http.createServer((req, res) => this.handleRequest(req, res));

    // Bind preferred port first so localStorage origin persists across restarts;
    // cleanly fall back to an ephemeral port (0) on EADDRINUSE/EACCES without premature rejection.
    let port: number;
    try {
      port = await tryListen(server, this.preferredPort, this.host);
    } catch (err: unknown) {
      const code = (err as NodeJS.ErrnoException | undefined)?.code;
      if (this.preferredPort !== 0 && (code === 'EADDRINUSE' || code === 'EACCES')) {
        port = await tryListen(server, 0, this.host);
      } else {
        throw err;
      }
    }

    // Separate runtime error handler attached only after initial bind succeeds
    server.on('error', (err) => {
      this.onError?.(err);
    });

    this.server = server;
    this.boundPort = port;
    return port;
  }

  async stop(): Promise<void> {
    const srv = this.server;
    this.agent.destroy();
    this.httpsAgent.destroy();
    this.server = null;
    this.boundPort = 0;
    if (!srv) return;
    await new Promise<void>((resolve) => {
      srv.close(() => resolve());
    });
  }

  private handleRequest(req: http.IncomingMessage, res: http.ServerResponse): void {
    const reqUrl = req.url || '/';

    if (reqUrl.split('?')[0] === SERVER_STATE_PATH && (req.method === 'GET' || req.method === 'HEAD')) {
      this.writeServerState(res);
      return;
    }

    if (isProxyRoute(reqUrl)) {
      this.proxyToBackend(req, res, reqUrl);
      return;
    }

    this.serveStaticSpa(reqUrl, res);
  }

  private writeServerState(res: http.ServerResponse): void {
    const snap = this.monitor?.snapshot();
    res.writeHead(200, { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' });
    res.end(JSON.stringify(snap ?? { state: 'unknown', detail: 'no monitor', target: this.getApiTarget() }));
  }

  private proxyToBackend(req: http.IncomingMessage, res: http.ServerResponse, reqUrl: string): void {
    const targetBase = this.getApiTarget();
    const parsed = parseServerUrl(targetBase);
    let target: URL;
    try {
      if (!parsed.ok) throw new Error(parsed.reason);
      target = new URL(reqUrl, parsed.origin);
    } catch {
      writeProxyError(res, { status: 502, target: targetBase, reason: 'Invalid backend server URL configured', code: 'server_unreachable', maybeRecorded: false });
      return;
    }

    // The server is known to be down: answer at once instead of making the cashier wait for a timeout.
    // /api/health still goes through, so the screen's own health check can see the server come back.
    const pathname = reqUrl.split('?')[0];
    const snap = this.monitor?.snapshot();
    // The builds are incompatible: refuse the till's writes here, at the one place every cashier write passes
    // through, and leave the rest of the app reachable - settings, reports and support must stay open in a shop
    // that is otherwise working. The refusal carries the same Arabic sentence the shell shows, with both numbers.
    if (snap?.state === 'version_mismatch' && isTillWrite(pathname, req.method)) {
      const server = snap.serverVersion ?? null;
      const client = snap.clientVersion || '';
      // the sale keeps the shell's own stored sentence (one wording on the counter and in the log); a return or a
      // refund gets the sentence for its own direction, built from the same two numbers
      const detail = isSaleWrite(pathname) || !client
        ? snap.detail || 'the terminal and the server are on different versions'
        : versionMismatchMessage(server, client, 'money');
      writeVersionRefusal(res, detail);
      return;
    }
    if (snap?.state === 'offline' && pathname !== '/api/health') {
      writeProxyError(res, { status: 503, target: targetBase, reason: snap.detail || 'server offline', code: 'server_offline', maybeRecorded: false, retryAfterSeconds: 3 });
      return;
    }

    const retryable = RETRYABLE_METHODS.has((req.method ?? 'GET').toUpperCase());
    this.forward(req, res, target, targetBase, retryable, true);
  }

  private forward(req: http.IncomingMessage, res: http.ServerResponse, target: URL, targetBase: string, retryable: boolean, firstAttempt: boolean): void {
    const isHttps = target.protocol === 'https:';
    const client = isHttps ? https : http;
    const headers: http.OutgoingHttpHeaders = { ...req.headers, host: target.host };
    for (const h of HOP_BY_HOP) delete headers[h];

    let answered = false;
    const proxyReq = client.request(
      target,
      { method: req.method, headers, agent: isHttps ? this.httpsAgent : this.agent },
      (proxyRes) => {
        answered = true;
        this.monitor?.reportSuccess();
        res.writeHead(proxyRes.statusCode || 502, proxyRes.headers);
        proxyRes.on('error', () => res.destroy());
        proxyRes.pipe(res);
      }
    );

    // the terminal closed the page or gave up: stop working for it
    res.on('close', () => {
      if (!res.writableEnded) proxyReq.destroy();
    });

    proxyReq.setTimeout(this.proxyTimeoutMs, () => {
      proxyReq.destroy(Object.assign(new Error('server did not answer in time'), { code: 'ETIMEDOUT' }));
    });

    proxyReq.on('error', (err: NodeJS.ErrnoException) => {
      if (answered) {
        res.destroy();
        return;
      }
      const code = err.code ?? '';
      if (retryable && firstAttempt && !res.destroyed) {
        // a read can safely run twice (RFC 9110 9.2.2): one more try covers a keep-alive socket the server already closed
        setTimeout(() => {
          if (!res.destroyed) this.forward(req, res, target, targetBase, retryable, false);
        }, this.retryDelayMs);
        return;
      }
      this.monitor?.reportFailure(err.message);
      const timedOut = code === 'ETIMEDOUT';
      writeProxyError(res, {
        status: timedOut ? 504 : 502,
        target: targetBase,
        reason: err.message,
        code: timedOut ? 'server_timeout' : 'server_unreachable',
        // refused / unreachable: the request never left this PC. Anything else (reset, timeout) may have reached the server.
        maybeRecorded: !retryable && !NEVER_SENT_CODES.has(code),
      });
    });

    // a retried read has no body to replay (the first attempt consumed the request stream)
    if (retryable) proxyReq.end();
    else req.pipe(proxyReq);
  }

  private serveStaticSpa(reqUrl: string, res: http.ServerResponse): void {
    const rawPathname = reqUrl.split('?')[0];
    let decodedPathname: string;
    try {
      decodedPathname = decodeURIComponent(rawPathname);
    } catch {
      res.writeHead(400, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end('Malformed request path');
      return;
    }

    // Guard against null bytes and directory traversal attempts outside frontendDist
    if (decodedPathname.includes('\0')) {
      res.writeHead(403, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end('Forbidden');
      return;
    }

    const normalizedSegments = decodedPathname.replace(/\\/g, '/').split('/');
    let depth = 0;
    for (const seg of normalizedSegments) {
      if (seg === '' || seg === '.') continue;
      if (seg === '..') {
        depth -= 1;
        if (depth < 0) {
          res.writeHead(403, { 'Content-Type': 'text/plain; charset=utf-8' });
          res.end('Forbidden');
          return;
        }
      } else {
        depth += 1;
      }
    }

    const rel = decodedPathname === '/' ? 'index.html' : decodedPathname.replace(/^\/+/, '');
    const candidate = path.resolve(this.frontendRoot, rel);
    // Containment via path.relative: any escape shows up as a leading '..' (or an
    // absolute path on another drive), and the request is refused before any fs call.
    const relativeToRoot = path.relative(this.frontendRoot, candidate);
    if (relativeToRoot === '..' || relativeToRoot.startsWith('..' + path.sep) || path.isAbsolute(relativeToRoot)) {
      res.writeHead(403, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end('Forbidden');
      return;
    }

    let filePath = candidate;
    let isFallbackIndex = false;
    if (!fs.existsSync(candidate) || fs.statSync(candidate).isDirectory()) {
      filePath = path.join(this.frontendRoot, 'index.html');
      isFallbackIndex = true;
    }

    if (!fs.existsSync(filePath)) {
      res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end('frontend/dist not found. Run "cd frontend && npm.cmd run build" first.');
      return;
    }

    const ext = path.extname(filePath).toLowerCase();
    const contentType = MIME_TYPES[ext] || 'application/octet-stream';
    const cacheControl =
      isFallbackIndex || ext === '.html'
        ? 'no-cache'
        : decodedPathname.startsWith('/assets/')
          ? 'public, max-age=31536000, immutable'
          : 'no-cache';

    res.writeHead(200, {
      'Content-Type': contentType,
      'Cache-Control': cacheControl,
      'Content-Security-Policy': APP_CSP,
      'X-Content-Type-Options': 'nosniff',
      'Referrer-Policy': 'no-referrer',
    });

    const stream = fs.createReadStream(filePath);
    stream.on('error', () => {
      if (!res.headersSent) {
        res.writeHead(500, { 'Content-Type': 'text/plain; charset=utf-8' });
      }
      res.end('Failed to read static asset');
    });
    stream.pipe(res);
  }
}
