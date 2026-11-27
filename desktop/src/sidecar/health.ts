import http from 'node:http';
import https from 'node:https';
import os from 'node:os';
import { URL } from 'node:url';
import { DesktopLanServer, HealthCheckResult } from '../shared/types';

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

export function getLocalIpv4Subnets(): string[] {
  const interfaces = os.networkInterfaces();
  const prefixes = new Set<string>();

  for (const entries of Object.values(interfaces)) {
    if (!entries) continue;
    for (const info of entries) {
      if (info.family !== 'IPv4' || info.internal) continue;
      if (info.address.startsWith('127.') || info.address.startsWith('169.254.')) continue;
      const octets = info.address.split('.');
      if (octets.length === 4) {
        prefixes.add(`${octets[0]}.${octets[1]}.${octets[2]}`);
      }
    }
  }

  return Array.from(prefixes);
}

export interface DiscoverLanOptions {
  timeoutMs?: number;
  concurrency?: number;
  hosts?: string[];
  probeFn?: (url: string, timeoutMs: number) => Promise<HealthCheckResult>;
}

export async function discoverLanServers(
  port = 8000,
  options: DiscoverLanOptions = {}
): Promise<DesktopLanServer[]> {
  const validPort = Number.isInteger(port) && port >= 1 && port <= 65535 ? port : 8000;
  const timeoutMs = Math.max(100, options.timeoutMs ?? 350);
  const concurrency = Math.max(1, Math.min(64, options.concurrency ?? 32));
  const probe = options.probeFn ?? httpHealthCheck;

  let targets: string[];
  if (options.hosts) {
    targets = options.hosts;
  } else {
    const subnets = getLocalIpv4Subnets();
    targets = [];
    for (const prefix of subnets) {
      for (let host = 1; host <= 254; host++) {
        targets.push(`http://${prefix}.${host}:${validPort}`);
      }
    }
  }

  if (targets.length === 0) {
    return [];
  }

  const discovered: DesktopLanServer[] = [];
  let cursor = 0;

  async function worker(): Promise<void> {
    while (cursor < targets.length) {
      const idx = cursor;
      cursor += 1;
      const url = targets[idx];
      const res = await probe(url, timeoutMs);
      if (!res.ok) continue;
      const parsed = parseHealthSystem(res.detail || '');
      if (parsed.isPharmaCore || (res.system && /pharmacore/i.test(res.system))) {
        discovered.push({
          url,
          latencyMs: res.latencyMs,
          system: parsed.system ?? res.system ?? 'PharmaCore',
        });
      }
    }
  }

  const workerCount = Math.min(concurrency, targets.length);
  await Promise.all(Array.from({ length: workerCount }, () => worker()));

  discovered.sort((a, b) => a.latencyMs - b.latencyMs);
  return discovered;
}
