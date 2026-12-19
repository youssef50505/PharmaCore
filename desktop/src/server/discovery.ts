import http from 'node:http';
import os from 'node:os';
import type { DesktopLanServer } from '../shared/types';
import { isPrivateIPv4, parseServerUrl } from './serverUrl';

/**
 * LAN server discovery for POS terminals.
 *
 * Hardening over a plain "GET every address" scan:
 *  - only private IPv4 networks, only the terminal's own subnet(s), never its own address, at most MAX_TARGETS hosts;
 *  - a probe never follows redirects, reads at most MAX_BODY_BYTES, and needs a JSON /api/health answer whose
 *    `system` names PharmaCore (a router admin page or another app on port 8000 is not a server);
 *  - one overall deadline, so a quiet network cannot keep the settings screen spinning;
 *  - results are de-duplicated and sorted: healthy first, then by latency.
 */

export const MAX_BODY_BYTES = 4096;
export const MAX_TARGETS = 1024;
export const DEFAULT_DEADLINE_MS = 8000;

export interface ProbeResult {
  /** HTTP status, 0 when nothing answered. */
  status: number;
  latencyMs: number;
  body: string;
  error?: string;
}

export type ProbeFn = (url: string, timeoutMs: number) => Promise<ProbeResult>;

export interface HealthVerdict {
  isPharmaCore: boolean;
  healthy: boolean;
  system?: string;
  /** The version the server declares as its own field (`version`), never parsed out of the `system` sentence. */
  version?: string;
}

/** Strict reading of the /api/health answer: a PharmaCore server says `system: "PharmaCore ..."`. */
export function readHealth(status: number, body: string): HealthVerdict {
  if (status !== 200 && status !== 503) return { isPharmaCore: false, healthy: false };
  let parsed: unknown;
  try {
    parsed = JSON.parse(body);
  } catch {
    return { isPharmaCore: false, healthy: false };
  }
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return { isPharmaCore: false, healthy: false };
  const obj = parsed as Record<string, unknown>;
  const system = typeof obj.system === 'string' ? obj.system.slice(0, 80) : undefined;
  if (!system || !/^pharmacore\b/i.test(system)) return { isPharmaCore: false, healthy: false };
  const declared = typeof obj.version === 'string' ? obj.version.trim().slice(0, 40) : '';
  return {
    isPharmaCore: true,
    healthy: status === 200 && obj.status === 'ok',
    system,
    ...(declared ? { version: declared } : {}),
  };
}

/** One bounded GET /api/health: no redirects, body capped, hard timeout. Never throws. */
export function probeHealth(baseUrl: string, timeoutMs: number): Promise<ProbeResult> {
  const started = Date.now();
  return new Promise((resolve) => {
    let settled = false;
    let timer: NodeJS.Timeout | undefined;
    const done = (r: Omit<ProbeResult, 'latencyMs'>) => {
      if (settled) return;
      settled = true;
      if (timer) clearTimeout(timer);
      resolve({ ...r, latencyMs: Date.now() - started });
    };
    const parsed = parseServerUrl(baseUrl);
    if (!parsed.ok) {
      done({ status: 0, body: '', error: parsed.reason });
      return;
    }
    const req = http.get(`${parsed.origin}/api/health`, { agent: false, headers: { Accept: 'application/json' } }, (res) => {
      const chunks: Buffer[] = [];
      let size = 0;
      res.on('data', (c: Buffer) => {
        size += c.length;
        if (size > MAX_BODY_BYTES) {
          res.destroy();
          done({ status: res.statusCode ?? 0, body: '', error: 'answer too large' });
          return;
        }
        chunks.push(c);
      });
      res.on('end', () => done({ status: res.statusCode ?? 0, body: Buffer.concat(chunks).toString('utf8') }));
      res.on('error', (e) => done({ status: 0, body: '', error: e.message }));
    });
    timer = setTimeout(() => {
      req.destroy();
      done({ status: 0, body: '', error: 'timed out' });
    }, timeoutMs);
    req.on('error', (e) => done({ status: 0, body: '', error: e.message }));
  });
}

export interface LocalNetwork {
  address: string;
  netmask: string;
}

function ipToInt(ip: string): number {
  return ip.split('.').reduce((acc, o) => (acc << 8) + Number(o), 0) >>> 0;
}
function intToIp(n: number): string {
  return [n >>> 24, (n >>> 16) & 255, (n >>> 8) & 255, n & 255].join('.');
}

export function getLocalNetworks(): LocalNetwork[] {
  const out: LocalNetwork[] = [];
  for (const entries of Object.values(os.networkInterfaces())) {
    for (const info of entries ?? []) {
      if (info.family !== 'IPv4' || info.internal || !isPrivateIPv4(info.address)) continue;
      out.push({ address: info.address, netmask: info.netmask });
    }
  }
  return out;
}

/**
 * Host addresses to probe for the given networks. A subnet wider than /24 is cut down to the /24 around the
 * terminal (a /16 is 65k hosts); a /25 or /26 keeps its real size. Own addresses are skipped.
 */
export function buildTargets(networks: LocalNetwork[], port: number, max = MAX_TARGETS): string[] {
  const own = new Set(networks.map((n) => n.address));
  const seen = new Set<string>();
  const targets: string[] = [];
  for (const net of networks) {
    const ip = ipToInt(net.address);
    let mask = ipToInt(net.netmask);
    const prefix = mask.toString(2).replace(/0+$/, '').length;
    if (prefix < 24 || prefix > 30) mask = prefix > 30 ? ipToInt('255.255.255.252') : ipToInt('255.255.255.0');
    const network = (ip & mask) >>> 0;
    const broadcast = (network | (~mask >>> 0)) >>> 0;
    for (let a = network + 1; a < broadcast; a++) {
      const host = intToIp(a);
      if (own.has(host)) continue;
      const url = `http://${host}:${port}`;
      if (seen.has(url)) continue;
      seen.add(url);
      targets.push(url);
      if (targets.length >= max) return targets;
    }
  }
  return targets;
}

export interface DiscoverOptions {
  timeoutMs?: number;
  concurrency?: number;
  deadlineMs?: number;
  /** Explicit candidates (tests, "scan these hosts"); skips network detection. */
  hosts?: string[];
  networks?: LocalNetwork[];
  probe?: ProbeFn;
}

export interface DiscoveredServer extends DesktopLanServer {
  healthy: boolean;
}

export async function discoverLanServers(port = 8000, options: DiscoverOptions = {}): Promise<DiscoveredServer[]> {
  const validPort = Number.isInteger(port) && port >= 1 && port <= 65535 ? port : 8000;
  const timeoutMs = Math.max(100, options.timeoutMs ?? 400);
  const concurrency = Math.max(1, Math.min(64, options.concurrency ?? 32));
  const deadline = Date.now() + Math.max(500, options.deadlineMs ?? DEFAULT_DEADLINE_MS);
  const probe = options.probe ?? probeHealth;

  const targets = (options.hosts ?? buildTargets(options.networks ?? getLocalNetworks(), validPort)).slice(0, MAX_TARGETS);
  const found = new Map<string, DiscoveredServer>();
  let cursor = 0;

  async function worker(): Promise<void> {
    while (cursor < targets.length && Date.now() < deadline) {
      const url = targets[cursor++];
      let res: ProbeResult;
      try {
        res = await probe(url, Math.min(timeoutMs, Math.max(50, deadline - Date.now())));
      } catch {
        continue;
      }
      const verdict = readHealth(res.status, res.body);
      if (!verdict.isPharmaCore) continue;
      const parsed = parseServerUrl(url);
      const key = parsed.ok ? parsed.hostname + ':' + parsed.port : url;
      if (!found.has(key)) {
        found.set(key, { url: parsed.ok ? parsed.origin : url, latencyMs: res.latencyMs, system: verdict.system ?? 'PharmaCore', healthy: verdict.healthy });
      }
    }
  }

  await Promise.all(Array.from({ length: Math.min(concurrency, targets.length) }, () => worker()));
  return [...found.values()].sort((a, b) => Number(b.healthy) - Number(a.healthy) || a.latencyMs - b.latencyMs);
}
