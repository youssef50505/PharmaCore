import http from 'node:http';
import { isLoopbackHost } from '../server/serverUrl';

export interface ApiResponse {
  status: number;
  json: unknown;
}

/** Minimal JSON call to the local engine. Only loopback addresses are allowed: setup never talks to anything else. */
export function requestEngineJson(
  baseUrl: string,
  method: 'GET' | 'POST' | 'PUT',
  pathName: string,
  options: { body?: unknown; token?: string; setupToken?: string; timeoutMs?: number } = {}
): Promise<ApiResponse> {
  return new Promise((resolve, reject) => {
    let url: URL;
    try {
      url = new URL(pathName, baseUrl);
    } catch {
      reject(new Error('Invalid engine address'));
      return;
    }
    if (url.protocol !== 'http:' || !isLoopbackHost(url.hostname)) {
      reject(new Error('Setup only talks to the engine on this PC'));
      return;
    }
    const payload = options.body === undefined ? undefined : Buffer.from(JSON.stringify(options.body), 'utf-8');
    const headers: Record<string, string> = { Accept: 'application/json' };
    if (payload) {
      headers['Content-Type'] = 'application/json';
      headers['Content-Length'] = String(payload.length);
    }
    if (options.token) headers.Authorization = `Bearer ${options.token}`;
    // the engine's one-time setup code (#1975): required on the first-run writes, and never written to a log
    if (options.setupToken) headers['X-Setup-Token'] = options.setupToken;
    const req = http.request(url, { method, headers }, (res) => {
      const chunks: Buffer[] = [];
      res.on('data', (chunk: Buffer) => chunks.push(chunk));
      res.on('end', () => {
        const text = Buffer.concat(chunks).toString('utf-8');
        let json: unknown = null;
        try {
          json = text ? JSON.parse(text) : null;
        } catch {
          json = null;
        }
        resolve({ status: res.statusCode ?? 0, json });
      });
      res.on('error', reject);
    });
    req.setTimeout(options.timeoutMs ?? 20_000, () => req.destroy(new Error('The engine did not answer in time')));
    req.on('error', reject);
    if (payload) req.write(payload);
    req.end();
  });
}
