import path from 'node:path';
import { fileURLToPath } from 'node:url';

/**
 * Which addresses the app window may show, and which it may hand to the operating system.
 * The window shows only (a) its own loopback server on the port this run bound, and (b) the local pages shipped in
 * `assets/`. Anything else, including another program on 127.0.0.1 and any file on disk, is refused.
 */

const ALLOWED_EXTERNAL_HOSTS = new Set(['wa.me', 'api.whatsapp.com']);

export function isAllowedExternalUrl(rawUrl: string): boolean {
  try {
    const parsed = new URL(rawUrl);
    if (parsed.protocol !== 'https:') return false;
    if (parsed.username || parsed.password) return false;
    return ALLOWED_EXTERNAL_HOSTS.has(parsed.hostname.toLowerCase());
  } catch {
    return false;
  }
}

export interface TrustContext {
  /** Port the loopback server is listening on right now (0 while it is not up). */
  getLoopbackPort: () => number;
  /** Absolute path of the packaged `assets/` directory. */
  assetsDir: string;
}

export function isLoopbackAppUrl(rawUrl: string, loopbackPort: number): boolean {
  if (!Number.isInteger(loopbackPort) || loopbackPort <= 0) return false;
  try {
    const url = new URL(rawUrl);
    return url.protocol === 'http:' && url.hostname === '127.0.0.1' && url.port === String(loopbackPort) && !url.username && !url.password;
  } catch {
    return false;
  }
}

export function isLocalAssetPage(rawUrl: string, assetsDir: string): boolean {
  try {
    const url = new URL(rawUrl);
    if (url.protocol !== 'file:' || (url.hostname !== '' && url.hostname !== 'localhost')) return false;
    const file = path.resolve(fileURLToPath(url));
    const root = path.resolve(assetsDir);
    return file.startsWith(root + path.sep) && file.toLowerCase().endsWith('.html');
  } catch {
    return false;
  }
}

/** True for the addresses the main window is allowed to be on. */
export function isTrustedPageUrl(rawUrl: string, ctx: TrustContext): boolean {
  return isLoopbackAppUrl(rawUrl, ctx.getLoopbackPort()) || isLocalAssetPage(rawUrl, ctx.assetsDir);
}

/**
 * Requests the renderer may make. Everything the pages need is on the loopback server, in assets, or inline
 * (data:/blob:). A request to any other host is how a compromised page would send data out, so it is cancelled.
 */
export function isAllowedRequestUrl(rawUrl: string, ctx: TrustContext): boolean {
  let url: URL;
  try {
    url = new URL(rawUrl);
  } catch {
    return false;
  }
  switch (url.protocol) {
    case 'data:':
    case 'blob:':
    case 'devtools:':
      return true;
    case 'file:':
      return isLocalAssetPage(rawUrl, ctx.assetsDir) || isAssetFile(url, ctx.assetsDir);
    case 'http:':
    case 'ws:':
      return isLoopbackAppUrl(rawUrl.replace(/^ws:/, 'http:'), ctx.getLoopbackPort());
    default:
      return false;
  }
}

function isAssetFile(url: URL, assetsDir: string): boolean {
  try {
    const file = path.resolve(fileURLToPath(url));
    return file.startsWith(path.resolve(assetsDir) + path.sep);
  } catch {
    return false;
  }
}

export interface NavigationEventLike {
  preventDefault: () => void;
}

export interface HardenableContents {
  on: (event: string, listener: (...args: any[]) => void) => unknown;
  setWindowOpenHandler: (handler: (details: { url: string }) => { action: 'deny' }) => void;
}

export interface HardenDeps {
  openExternal: (url: string) => void | Promise<void>;
  log?: (message: string) => void;
}

/**
 * Locks one web contents down: no new windows, no navigation away from the app, no <webview>, redirects checked
 * the same way as navigations. An allowed external link (WhatsApp share) opens in the user's browser instead.
 */
export function hardenWebContents(contents: HardenableContents, ctx: TrustContext, deps: HardenDeps): void {
  const handleNavigation = (event: NavigationEventLike, targetUrl: string): void => {
    if (isTrustedPageUrl(targetUrl, ctx)) return;
    event.preventDefault();
    if (isAllowedExternalUrl(targetUrl)) {
      void deps.openExternal(targetUrl);
    } else {
      deps.log?.(`Blocked navigation to ${redact(targetUrl)}`);
    }
  };

  contents.setWindowOpenHandler(({ url }) => {
    if (isAllowedExternalUrl(url)) {
      void deps.openExternal(url);
    } else {
      deps.log?.(`Blocked new window for ${redact(url)}`);
    }
    return { action: 'deny' };
  });
  contents.on('will-navigate', (event: NavigationEventLike, targetUrl: string) => handleNavigation(event, targetUrl));
  contents.on('will-redirect', (event: NavigationEventLike, targetUrl: string) => handleNavigation(event, targetUrl));
  contents.on('will-attach-webview', (event: NavigationEventLike) => event.preventDefault());
}

/** Keeps paths and query strings (which can hold identifiers) out of the log. */
export function redact(rawUrl: string): string {
  try {
    const url = new URL(rawUrl);
    return url.protocol === 'data:' ? 'data:' : `${url.protocol}//${url.host}`;
  } catch {
    return 'an invalid address';
  }
}

export interface SessionLike {
  setPermissionRequestHandler: (handler: (...args: any[]) => void) => void;
  setPermissionCheckHandler: (handler: (...args: any[]) => boolean) => void;
  setDevicePermissionHandler?: (handler: (...args: any[]) => boolean) => void;
  webRequest: {
    onBeforeRequest: (
      filter: { urls: string[] },
      listener: (details: { url: string }, callback: (response: { cancel: boolean }) => void) => void
    ) => void;
  };
}

/**
 * The pharmacy app needs no browser permission (no camera, microphone, location, notifications, clipboard read),
 * so every request is refused, and requests to hosts other than the loopback server are cancelled.
 */
export function hardenSession(ses: SessionLike, ctx: TrustContext, log?: (message: string) => void): void {
  ses.setPermissionRequestHandler((_contents: unknown, permission: string, callback: (granted: boolean) => void) => {
    log?.(`Denied permission request: ${permission}`);
    callback(false);
  });
  ses.setPermissionCheckHandler(() => false);
  ses.setDevicePermissionHandler?.(() => false);
  ses.webRequest.onBeforeRequest({ urls: ['*://*/*', 'ws://*/*', 'wss://*/*'] }, (details, callback) => {
    const allowed = isAllowedRequestUrl(details.url, ctx);
    if (!allowed) log?.(`Blocked request to ${redact(details.url)}`);
    callback({ cancel: !allowed });
  });
}
