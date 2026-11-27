import fs from 'node:fs';
import http from 'node:http';
import https from 'node:https';
import path from 'node:path';
import { URL } from 'node:url';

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
}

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

function writeProxyError(res: http.ServerResponse, target: string, reason: string): void {
  if (res.headersSent) {
    res.end();
    return;
  }
  res.writeHead(502, { 'Content-Type': 'application/json; charset=utf-8' });
  res.end(
    JSON.stringify({
      detail: `تعذر الاتصال بخادم فارما كور (${target}) / PharmaCore backend unreachable: ${reason}`,
      error_ar: 'تعذر الاتصال بخادم فارما كور — تحقق من تشغيل المحرك أو إعدادات الشبكة',
      error_en: `PharmaCore backend unreachable (${target}): ${reason}`,
      target,
    })
  );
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
  private server: http.Server | null = null;
  private boundPort = 0;

  constructor(options: LoopbackServerOptions) {
    this.frontendRoot = path.resolve(options.frontendDist);
    this.getApiTarget = options.getApiTarget;
    this.preferredPort = options.preferredPort ?? 18421;
    this.host = options.host ?? '127.0.0.1';
    this.onError = options.onError;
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
    this.server = null;
    this.boundPort = 0;
    if (!srv) return;
    await new Promise<void>((resolve) => {
      srv.close(() => resolve());
    });
  }

  private handleRequest(req: http.IncomingMessage, res: http.ServerResponse): void {
    const reqUrl = req.url || '/';

    if (isProxyRoute(reqUrl)) {
      this.proxyToBackend(req, res, reqUrl);
      return;
    }

    this.serveStaticSpa(reqUrl, res);
  }

  private proxyToBackend(req: http.IncomingMessage, res: http.ServerResponse, reqUrl: string): void {
    const targetBase = this.getApiTarget();
    let target: URL;
    try {
      target = new URL(reqUrl, targetBase);
    } catch {
      writeProxyError(res, targetBase, 'Invalid backend server URL configured');
      return;
    }

    const client = target.protocol === 'https:' ? https : http;
    const headers: http.OutgoingHttpHeaders = {
      ...req.headers,
      host: target.host,
    };

    const proxyReq = client.request(
      target,
      { method: req.method, headers },
      (proxyRes) => {
        res.writeHead(proxyRes.statusCode || 502, proxyRes.headers);
        proxyRes.pipe(res);
      }
    );

    proxyReq.on('error', (err) => {
      writeProxyError(res, targetBase, err.message);
    });

    req.pipe(proxyReq);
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
    const insideRoot =
      candidate === this.frontendRoot || candidate.startsWith(this.frontendRoot + path.sep);

    if (!insideRoot) {
      res.writeHead(403, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end('Forbidden');
      return;
    }

    let filePath = candidate;
    let isFallbackIndex = false;
    if (!fs.existsSync(filePath) || fs.statSync(filePath).isDirectory()) {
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
