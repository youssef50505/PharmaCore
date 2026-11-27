import http from 'node:http';
import https from 'node:https';
import { URL } from 'node:url';
import { HealthCheckResult } from '../shared/types';

export function parseHealthSystem(body: string): { isPharmaCore: boolean; system?: string } {
  try {
    const parsed = JSON.parse(body) as Record<string, unknown>;
    const system = typeof parsed.system === 'string' ? parsed.system : undefined;
    const mode = typeof parsed.mode === 'string' ? parsed.mode : '';
    const isPharmaCore = Boolean(
      (system && /pharmacore/i.test(system)) || /pharmacy/i.test(mode)
    );
    return { isPharmaCore, system };
  } catch {
    return { isPharmaCore: false };
  }
}

export async function httpHealthCheck(targetBaseUrl: string, timeoutMs = 4000): Promise<HealthCheckResult> {
  const started = Date.now();
  return new Promise((resolve) => {
    try {
      const normalized = targetBaseUrl.trim().replace(/\/+$/, '');
      const u = new URL('/api/health', normalized);
      const client = u.protocol === 'https:' ? https : http;
      const req = client.get(u, { timeout: timeoutMs }, (res) => {
        let body = '';
        res.on('data', (chunk) => {
          if (body.length < 4096) {
            body += String(chunk);
          }
        });
        res.on('end', () => {
          const status = res.statusCode ?? 500;
          const ok = status >= 200 && status < 300;
          const { system } = parseHealthSystem(body);
          resolve({
            ok,
            latencyMs: Date.now() - started,
            detail: body.slice(0, 240),
            system,
          });
        });
      });

      req.on('error', (err) => {
        resolve({
          ok: false,
          latencyMs: Date.now() - started,
          detail: err.message,
        });
      });

      req.on('timeout', () => {
        req.destroy();
        resolve({
          ok: false,
          latencyMs: Date.now() - started,
          detail: 'Connection timed out',
        });
      });
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : 'Invalid URL';
      resolve({
        ok: false,
        latencyMs: Date.now() - started,
        detail: msg,
      });
    }
  });
}

// LAN discovery lives in server/discovery.ts (private subnets only, strict PharmaCore check, deadline).
// Re-exported so existing importers keep working; ipc/handlers.ts can import it from there directly.
export { discoverLanServers } from '../server/discovery';
