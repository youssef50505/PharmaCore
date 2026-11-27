import http from 'node:http';
import https from 'node:https';
import { URL } from 'node:url';
import { DesktopUpdateInfo } from '../shared/types';

export function parseSemver(version: string): [number, number, number] {
  const cleaned = String(version || '0.0.0')
    .trim()
    .replace(/^v/i, '')
    .split('-')[0];
  const parts = cleaned.split('.').map((p) => {
    const n = Number.parseInt(p, 10);
    return Number.isFinite(n) && n >= 0 ? n : 0;
  });
  return [parts[0] ?? 0, parts[1] ?? 0, parts[2] ?? 0];
}

export function compareSemver(a: string, b: string): number {
  const pa = parseSemver(a);
  const pb = parseSemver(b);
  for (let i = 0; i < 3; i++) {
    if (pa[i] > pb[i]) return 1;
    if (pa[i] < pb[i]) return -1;
  }
  return 0;
}

export interface UpdateCheckerOptions {
  currentVersion: string;
  feedUrl?: string;
  timeoutMs?: number;
  cacheTtlMs?: number;
  fetchJsonFn?: (url: string, timeoutMs: number) => Promise<Record<string, unknown>>;
}

function fetchJsonHttp(url: string, timeoutMs: number): Promise<Record<string, unknown>> {
  return new Promise((resolve, reject) => {
    let parsed: URL;
    try {
      parsed = new URL(url);
    } catch {
      reject(new Error('Invalid update feed URL'));
      return;
    }

    const client = parsed.protocol === 'https:' ? https : http;
    const req = client.get(
      parsed,
      {
        timeout: timeoutMs,
        headers: {
          'User-Agent': 'PharmaCore-ERP-Desktop',
          Accept: 'application/json',
        },
      },
      (res) => {
        let body = '';
        res.on('data', (chunk) => {
          if (body.length < 256_000) {
            body += String(chunk);
          }
        });
        res.on('end', () => {
          const status = res.statusCode ?? 500;
          if (status < 200 || status >= 300) {
            reject(new Error(`Update feed returned HTTP ${status}`));
            return;
          }
          try {
            const json = JSON.parse(body) as Record<string, unknown>;
            resolve(json);
          } catch {
            reject(new Error('Update feed did not return valid JSON'));
          }
        });
      }
    );

    req.on('error', (err) => reject(err));
    req.on('timeout', () => {
      req.destroy();
      reject(new Error('Update check timed out (offline or unreachable)'));
    });
  });
}

export class DesktopUpdater {
  private cached: { feedUrl: string; timestamp: number; result: DesktopUpdateInfo } | null = null;
  private readonly cacheTtlMs: number;
  private readonly fetchJsonFn: (url: string, timeoutMs: number) => Promise<Record<string, unknown>>;

  constructor(options: Pick<UpdateCheckerOptions, 'cacheTtlMs' | 'fetchJsonFn'> = {}) {
    this.cacheTtlMs = options.cacheTtlMs ?? 5 * 60 * 1000;
    this.fetchJsonFn = options.fetchJsonFn ?? fetchJsonHttp;
  }

  clearCache(): void {
    this.cached = null;
  }

  async checkForUpdates(
    currentVersion: string,
    feedUrl?: string,
    timeoutMs = 5000
  ): Promise<DesktopUpdateInfo> {
    const resolvedFeed = (feedUrl || process.env.PHARMACORE_UPDATE_FEED_URL || '').trim();

    if (!resolvedFeed) {
      return {
        checked: true,
        currentVersion,
        latestVersion: currentVersion,
        updateAvailable: false,
        notes: 'No update feed URL configured (offline mode).',
      };
    }

    if (
      this.cached &&
      this.cached.feedUrl === resolvedFeed &&
      Date.now() - this.cached.timestamp < this.cacheTtlMs
    ) {
      return { ...this.cached.result };
    }

    try {
      const data = await this.fetchJsonFn(resolvedFeed, timeoutMs);
      const rawLatest =
        (typeof data.tag_name === 'string' && data.tag_name) ||
        (typeof data.latestVersion === 'string' && data.latestVersion) ||
        (typeof data.version === 'string' && data.version) ||
        '';
      const latestVersion = rawLatest.trim().replace(/^v/i, '');

      if (!latestVersion) {
        const result: DesktopUpdateInfo = {
          checked: false,
          currentVersion,
          updateAvailable: false,
          error: 'Update feed response missing version/tag_name field',
        };
        return result;
      }

      const releaseUrl =
        (typeof data.html_url === 'string' && data.html_url) ||
        (typeof data.releaseUrl === 'string' && data.releaseUrl) ||
        (typeof data.url === 'string' && data.url) ||
        undefined;
      const notes =
        (typeof data.body === 'string' && data.body.slice(0, 2000)) ||
        (typeof data.notes === 'string' && data.notes.slice(0, 2000)) ||
        undefined;

      const updateAvailable = compareSemver(latestVersion, currentVersion) > 0;
      const result: DesktopUpdateInfo = {
        checked: true,
        currentVersion,
        latestVersion,
        updateAvailable,
        releaseUrl,
        notes,
      };
      this.cached = { feedUrl: resolvedFeed, timestamp: Date.now(), result };
      return { ...result };
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : String(err);
      return {
        checked: false,
        currentVersion,
        updateAvailable: false,
        error: msg,
      };
    }
  }
}
