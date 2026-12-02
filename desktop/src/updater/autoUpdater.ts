import http from 'node:http';
import https from 'node:https';
import { URL } from 'node:url';
import { DesktopUpdateInfo } from '../shared/types';

/** Release feed used when the user has not configured `updateFeedUrl`. Must match `publish.url` in electron-builder.config.cjs. */
export const DEFAULT_UPDATE_FEED_URL = 'https://github.com/youssef50505/PharmaCore/releases/latest/download';

/**
 * The release page comes from a remote feed and the menu hands it to the operating system's browser opener.
 * Keep only a plain web address (http or https, no embedded credentials); anything else (file:, smb:, a custom
 * app protocol) is dropped, so a bad feed can make the update check say "no page" but never launch a program.
 */
export function safeReleaseUrl(raw: string | undefined): string | undefined {
  if (!raw) return undefined;
  try {
    const url = new URL(raw);
    if (url.protocol !== 'https:' && url.protocol !== 'http:') return undefined;
    if (url.username || url.password) return undefined;
    return url.toString();
  } catch {
    return undefined;
  }
}

export interface ParsedSemver {
  core: [number, number, number];
  prerelease: string[];
}

export function parseSemver(version: string): ParsedSemver {
  const cleaned = String(version || '0.0.0')
    .trim()
    .replace(/^v/i, '')
    .split('+')[0];
  const dash = cleaned.indexOf('-');
  const corePart = dash === -1 ? cleaned : cleaned.slice(0, dash);
  const pre = dash === -1 ? '' : cleaned.slice(dash + 1);
  const parts = corePart.split('.').map((p) => {
    const n = Number.parseInt(p, 10);
    return Number.isFinite(n) && n >= 0 ? n : 0;
  });
  return {
    core: [parts[0] ?? 0, parts[1] ?? 0, parts[2] ?? 0],
    prerelease: pre ? pre.split('.') : [],
  };
}

/** Compare identifiers such as "rc2" and "rc10" by their text and then their number, so rc10 is newer than rc2. */
function compareIdentifier(a: string, b: string): number {
  const na = /^\d+$/.test(a);
  const nb = /^\d+$/.test(b);
  if (na && nb) return Math.sign(Number(a) - Number(b));
  if (na) return -1;
  if (nb) return 1;
  const ma = /^(.*?)(\d+)$/.exec(a);
  const mb = /^(.*?)(\d+)$/.exec(b);
  if (ma && mb && ma[1] === mb[1]) return Math.sign(Number(ma[2]) - Number(mb[2]));
  return a < b ? -1 : a > b ? 1 : 0;
}

/** Semver ordering: a release is newer than any of its own pre-releases (2.0.0 > 2.0.0-rc1). */
export function compareSemver(a: string, b: string): number {
  const pa = parseSemver(a);
  const pb = parseSemver(b);
  for (let i = 0; i < 3; i++) {
    if (pa.core[i] > pb.core[i]) return 1;
    if (pa.core[i] < pb.core[i]) return -1;
  }
  if (pa.prerelease.length === 0 && pb.prerelease.length === 0) return 0;
  if (pa.prerelease.length === 0) return 1;
  if (pb.prerelease.length === 0) return -1;
  const len = Math.max(pa.prerelease.length, pb.prerelease.length);
  for (let i = 0; i < len; i++) {
    const x = pa.prerelease[i];
    const y = pb.prerelease[i];
    if (x === undefined) return -1;
    if (y === undefined) return 1;
    const c = compareIdentifier(x, y);
    if (c !== 0) return c;
  }
  return 0;
}

export interface LatestYml {
  version: string;
  path?: string;
  releaseDate?: string;
}

/** Read the few top-level keys of electron-builder's latest.yml that the update check needs. */
export function parseLatestYml(text: string): LatestYml | null {
  const pick = (key: string): string | undefined => {
    const m = new RegExp(`^${key}:\\s*(.+?)\\s*$`, 'm').exec(text);
    if (!m) return undefined;
    return m[1].replace(/^['"]|['"]$/g, '');
  };
  const version = pick('version');
  if (!version) return null;
  const firstFile = /^\s*-\s*url:\s*(.+?)\s*$/m.exec(text);
  return {
    version,
    path: pick('path') ?? (firstFile ? firstFile[1].replace(/^['"]|['"]$/g, '') : undefined),
    releaseDate: pick('releaseDate'),
  };
}

/** True when the configured feed is a JSON document (GitHub API or custom) rather than a latest.yml folder. */
export function isJsonFeed(feedUrl: string): boolean {
  const lower = feedUrl.toLowerCase().split('?')[0];
  if (lower.endsWith('.json')) return true;
  // Hostname must be exactly api.github.com: a substring match would also accept
  // look-alike hosts (api.github.com.evil.example) or paths on another host.
  let host: string;
  try {
    host = new URL(feedUrl).hostname.toLowerCase();
  } catch {
    return false;
  }
  return host === 'api.github.com';
}

function latestYmlUrl(feedUrl: string): string {
  const clean = feedUrl.split('?')[0];
  if (clean.toLowerCase().endsWith('.yml')) return feedUrl;
  return `${clean.replace(/\/+$/, '')}/latest.yml`;
}

export interface UpdateCheckerOptions {
  currentVersion: string;
  feedUrl?: string;
  timeoutMs?: number;
  cacheTtlMs?: number;
  fetchJsonFn?: (url: string, timeoutMs: number) => Promise<Record<string, unknown>>;
  fetchTextFn?: (url: string, timeoutMs: number) => Promise<string>;
  /** Feed used when neither the saved config nor PHARMACORE_UPDATE_FEED_URL sets one. Empty means offline mode. */
  defaultFeedUrl?: string;
}


/**
 * A feed redirect stays on the plain web: http or https only, no embedded credentials, and never a
 * downgrade from https to http (a hostile network could otherwise swap the feed answer for a plaintext
 * one). Anything else (file:, smb:, a custom app protocol, a bad address) is dropped and the update
 * check fails as a feed error instead of following it.
 */
export function safeRedirectUrl(currentUrl: string, location: string): string | undefined {
  let next: URL;
  try {
    next = new URL(location, currentUrl);
  } catch {
    return undefined;
  }
  if (next.protocol !== 'https:' && next.protocol !== 'http:') return undefined;
  if (next.username || next.password) return undefined;
  try {
    if (new URL(currentUrl).protocol === 'https:' && next.protocol === 'http:') return undefined;
  } catch {
    return undefined;
  }
  return next.toString();
}

function fetchTextHttp(url: string, timeoutMs: number, accept = 'text/plain, */*', redirectsLeft = 5): Promise<string> {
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
      { timeout: timeoutMs, headers: { 'User-Agent': 'PharmaCore-ERP-Desktop', Accept: accept } },
      (res) => {
        const status = res.statusCode ?? 500;
        if (status >= 300 && status < 400 && res.headers.location) {
          res.resume();
          if (redirectsLeft <= 0) {
            reject(new Error('Update feed redirected too many times'));
            return;
          }
          const next = safeRedirectUrl(parsed.toString(), res.headers.location);
          if (!next) {
            reject(new Error('Update feed redirected somewhere unsafe'));
            return;
          }
          fetchTextHttp(next, timeoutMs, accept, redirectsLeft - 1).then(resolve, reject);
          return;
        }
        let body = '';
        res.on('data', (chunk) => {
          if (body.length < 256_000) {
            body += String(chunk);
          }
        });
        res.on('end', () => {
          if (status < 200 || status >= 300) {
            reject(new Error(`Update feed returned HTTP ${status}`));
            return;
          }
          resolve(body);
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

async function fetchJsonHttp(url: string, timeoutMs: number): Promise<Record<string, unknown>> {
  const body = await fetchTextHttp(url, timeoutMs, 'application/json');
  try {
    return JSON.parse(body) as Record<string, unknown>;
  } catch {
    throw new Error('Update feed did not return valid JSON');
  }
}

export class DesktopUpdater {
  private cached: { feedUrl: string; timestamp: number; result: DesktopUpdateInfo } | null = null;
  private readonly cacheTtlMs: number;
  private readonly defaultFeedUrl: string;
  private readonly fetchJsonFn: (url: string, timeoutMs: number) => Promise<Record<string, unknown>>;
  private readonly fetchTextFn: (url: string, timeoutMs: number) => Promise<string>;

  constructor(options: Pick<UpdateCheckerOptions, 'cacheTtlMs' | 'fetchJsonFn' | 'fetchTextFn' | 'defaultFeedUrl'> = {}) {
    this.defaultFeedUrl = options.defaultFeedUrl ?? '';
    this.cacheTtlMs = options.cacheTtlMs ?? 5 * 60 * 1000;
    this.fetchJsonFn = options.fetchJsonFn ?? fetchJsonHttp;
    this.fetchTextFn = options.fetchTextFn ?? ((url, ms) => fetchTextHttp(url, ms));
  }

  clearCache(): void {
    this.cached = null;
  }

  async checkForUpdates(
    currentVersion: string,
    feedUrl?: string,
    timeoutMs = 5000
  ): Promise<DesktopUpdateInfo> {
    const resolvedFeed = (feedUrl || process.env.PHARMACORE_UPDATE_FEED_URL || this.defaultFeedUrl).trim();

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
      let data: Record<string, unknown>;
      let releaseDate: string | undefined;
      if (isJsonFeed(resolvedFeed)) {
        data = await this.fetchJsonFn(resolvedFeed, timeoutMs);
      } else {
        const parsed = parseLatestYml(await this.fetchTextFn(latestYmlUrl(resolvedFeed), timeoutMs));
        if (!parsed) {
          return {
            checked: false,
            currentVersion,
            updateAvailable: false,
            error: 'Update feed latest.yml has no version field',
          };
        }
        releaseDate = parsed.releaseDate;
        data = {
          version: parsed.version,
          releaseUrl: parsed.path ? new URL(parsed.path, `${resolvedFeed.replace(/\/+$/, '')}/`).toString() : undefined,
          notes: releaseDate ? `Released ${releaseDate}` : undefined,
        };
      }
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

      const releaseUrl = safeReleaseUrl(
        (typeof data.html_url === 'string' && data.html_url) ||
          (typeof data.releaseUrl === 'string' && data.releaseUrl) ||
          (typeof data.url === 'string' && data.url) ||
          undefined,
      );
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
