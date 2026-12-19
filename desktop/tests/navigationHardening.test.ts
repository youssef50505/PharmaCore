import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { describe, expect, it } from 'vitest';
import {
  HardenableContents,
  SessionLike,
  hardenSession,
  hardenWebContents,
  isAllowedRequestUrl,
  isTrustedPageUrl,
  redact,
} from '../src/security/navigation';

// Everything here runs against plain stub objects shaped like a web contents and a session.
// The electron module is not loaded.

const assetsDir = path.resolve('/opt/pharmacore/assets');
const asset = (name: string) => pathToFileURL(path.join(assetsDir, name)).href;
const ctx = (port = 8123) => ({ getLoopbackPort: () => port, assetsDir });

describe('isTrustedPageUrl', () => {
  it('trusts our loopback port and our html pages only', () => {
    expect(isTrustedPageUrl('http://127.0.0.1:8123/app', ctx())).toBe(true);
    expect(isTrustedPageUrl(asset('splash.html'), ctx())).toBe(true);
    expect(isTrustedPageUrl('http://127.0.0.1:8124/app', ctx())).toBe(false);
    expect(isTrustedPageUrl('https://example.com/', ctx())).toBe(false);
    expect(isTrustedPageUrl(asset('logo.png'), ctx())).toBe(false);
  });
  it('trusts nothing on loopback while the server is down (port 0)', () => {
    expect(isTrustedPageUrl('http://127.0.0.1:0/', ctx(0))).toBe(false);
    expect(isTrustedPageUrl('http://127.0.0.1/', ctx(0))).toBe(false);
  });
});

describe('isAllowedRequestUrl', () => {
  it('allows inline data, blob and devtools addresses', () => {
    for (const u of ['data:text/plain,hi', 'blob:http://127.0.0.1:8123/abc', 'devtools://devtools/bundled/x.html']) {
      expect(isAllowedRequestUrl(u, ctx())).toBe(true);
    }
  });
  it('allows files inside assets, html or not, and nothing outside', () => {
    expect(isAllowedRequestUrl(asset('wizard.html'), ctx())).toBe(true);
    expect(isAllowedRequestUrl(asset('fonts/cairo.woff2'), ctx())).toBe(true);
    expect(isAllowedRequestUrl(pathToFileURL('/etc/passwd').href, ctx())).toBe(false);
    expect(isAllowedRequestUrl(pathToFileURL(path.join(assetsDir, '..', 'secret.txt')).href, ctx())).toBe(false);
    expect(isAllowedRequestUrl(pathToFileURL(assetsDir + '-other/a.png').href, ctx())).toBe(false);
  });
  it('allows http and ws to our own loopback port only', () => {
    expect(isAllowedRequestUrl('http://127.0.0.1:8123/api/sales', ctx())).toBe(true);
    expect(isAllowedRequestUrl('ws://127.0.0.1:8123/ws', ctx())).toBe(true);
    expect(isAllowedRequestUrl('http://127.0.0.1:9999/api', ctx())).toBe(false);
    expect(isAllowedRequestUrl('ws://127.0.0.1:9999/ws', ctx())).toBe(false);
    expect(isAllowedRequestUrl('http://localhost:8123/api', ctx())).toBe(false);
    expect(isAllowedRequestUrl('http://evil.example/x', ctx())).toBe(false);
    expect(isAllowedRequestUrl('http://user:pw@127.0.0.1:8123/', ctx())).toBe(false);
  });
  it('refuses https, wss, ftp and unparseable addresses', () => {
    for (const u of ['https://127.0.0.1:8123/', 'wss://127.0.0.1:8123/', 'ftp://127.0.0.1/', 'not a url', '']) {
      expect(isAllowedRequestUrl(u, ctx())).toBe(false);
    }
  });
});

describe('redact', () => {
  it('keeps scheme and host, drops path, query and credentials', () => {
    expect(redact('https://example.com/patients/42?name=Ali')).toBe('https://example.com');
    expect(redact('http://127.0.0.1:8123/api/x?token=abc')).toBe('http://127.0.0.1:8123');
    expect(redact('https://u:pw@example.com:8443/a')).toBe('https://example.com:8443');
  });
  it('data addresses collapse to data: and garbage is named as invalid', () => {
    expect(redact('data:text/html,<h1>secret</h1>')).toBe('data:');
    expect(redact('::::')).toBe('an invalid address');
  });
});

function fakeContents() {
  const handlers: Record<string, (...a: any[]) => void> = {};
  let windowOpen: ((d: { url: string }) => { action: 'deny' }) | undefined;
  const contents: HardenableContents = {
    on: (event, listener) => {
      handlers[event] = listener;
    },
    setWindowOpenHandler: (h) => {
      windowOpen = h;
    },
  };
  return { contents, handlers, open: (url: string) => windowOpen!({ url }) };
}

describe('hardenWebContents', () => {
  const run = () => {
    const f = fakeContents();
    const opened: string[] = [];
    const logs: string[] = [];
    hardenWebContents(f.contents, ctx(), { openExternal: (u) => void opened.push(u), log: (m) => logs.push(m) });
    return { ...f, opened, logs };
  };
  const nav = (h: ReturnType<typeof run>, event: 'will-navigate' | 'will-redirect', url: string) => {
    let prevented = false;
    h.handlers[event]({ preventDefault: () => (prevented = true) }, url);
    return prevented;
  };

  it('lets the app navigate inside itself', () => {
    const h = run();
    expect(nav(h, 'will-navigate', 'http://127.0.0.1:8123/inventory')).toBe(false);
    expect(nav(h, 'will-redirect', asset('wizard.html'))).toBe(false);
    expect(h.opened).toEqual([]);
    expect(h.logs).toEqual([]);
  });
  it('blocks navigation to a foreign site and logs only scheme and host', () => {
    const h = run();
    expect(nav(h, 'will-navigate', 'https://evil.example/steal?x=1')).toBe(true);
    expect(h.opened).toEqual([]);
    expect(h.logs).toEqual(['Blocked navigation to https://evil.example']);
  });
  it('blocks a redirect off the app the same way', () => {
    const h = run();
    expect(nav(h, 'will-redirect', 'http://127.0.0.1:9/x')).toBe(true);
    expect(h.logs).toEqual(['Blocked navigation to http://127.0.0.1:9']);
  });
  it('sends an allowed WhatsApp link to the browser instead of the window', () => {
    const h = run();
    expect(nav(h, 'will-navigate', 'https://wa.me/201000000000?text=hi')).toBe(true);
    expect(h.opened).toEqual(['https://wa.me/201000000000?text=hi']);
  });
  it('denies every new window, opening only allowed external links', () => {
    const h = run();
    expect(h.open('https://api.whatsapp.com/send?phone=1')).toEqual({ action: 'deny' });
    expect(h.opened).toEqual(['https://api.whatsapp.com/send?phone=1']);
    expect(h.open('https://evil.example/')).toEqual({ action: 'deny' });
    expect(h.opened).toHaveLength(1);
    expect(h.logs).toEqual(['Blocked new window for https://evil.example']);
  });
  it('prevents <webview> attachment', () => {
    const h = run();
    let prevented = false;
    h.handlers['will-attach-webview']({ preventDefault: () => (prevented = true) });
    expect(prevented).toBe(true);
  });
});

describe('hardenSession', () => {
  function fakeSession() {
    const s: any = { calls: {} };
    const session: SessionLike = {
      setPermissionRequestHandler: (h) => (s.request = h),
      setPermissionCheckHandler: (h) => (s.check = h),
      setDevicePermissionHandler: (h) => (s.device = h),
      webRequest: { onBeforeRequest: (filter, l) => ((s.filter = filter), (s.listener = l)) },
    };
    return { session, s };
  }
  it('denies every permission request, check and device grant', () => {
    const { session, s } = fakeSession();
    const logs: string[] = [];
    hardenSession(session, ctx(), (m) => logs.push(m));
    let granted: boolean | undefined;
    s.request({}, 'media', (g: boolean) => (granted = g));
    expect(granted).toBe(false);
    expect(logs).toEqual(['Denied permission request: media']);
    expect(s.check()).toBe(false);
    expect(s.device()).toBe(false);
  });
  it('cancels requests that are not the loopback server, assets or inline data', () => {
    const { session, s } = fakeSession();
    const logs: string[] = [];
    hardenSession(session, ctx(), (m) => logs.push(m));
    expect(s.filter.urls).toEqual(['*://*/*', 'ws://*/*', 'wss://*/*']);
    const verdict = (url: string) => {
      let r: { cancel: boolean } | undefined;
      s.listener({ url }, (x: { cancel: boolean }) => (r = x));
      return r;
    };
    expect(verdict('http://127.0.0.1:8123/api/x')).toEqual({ cancel: false });
    expect(verdict('https://telemetry.example/p?id=7')).toEqual({ cancel: true });
    expect(logs).toEqual(['Blocked request to https://telemetry.example']);
  });
  it('works when the session has no device permission hook', () => {
    const { session } = fakeSession();
    delete (session as Partial<SessionLike>).setDevicePermissionHandler;
    expect(() => hardenSession(session, ctx())).not.toThrow();
  });
});
