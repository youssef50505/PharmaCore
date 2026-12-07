/**
 * The build this bundle is, against the build the server says it is.
 *
 * A till on a LAN talks to a server somebody else updates. When the two builds differ nothing fails loudly: the
 * first sale answers 422 and the shop stops, with nothing on screen saying why. So the two strings are compared
 * before the till is usable, exactly and with no tolerance ("2.0.10" is not "2.0.10.1", and "2.0.9" is not close
 * enough), and a server that does not name its version is not trusted to be the same build as this one.
 */

declare const __APP_VERSION__: string;

/** This bundle's version, injected at build time from frontend/package.json (vite `define`). */
export const CLIENT_VERSION: string = typeof __APP_VERSION__ === 'string' && __APP_VERSION__ ? __APP_VERSION__ : 'unknown';

export const HEALTH_PATH = '/api/health';

export type VersionVerdict =
  | { state: 'ok'; client: string; server: string }
  | { state: 'mismatch'; client: string; server: string | null }
  | { state: 'unreachable'; client: string; reason: string };

/** Asks the server which build it is. No token: the check runs before anyone signs in, and /api/health is open. */
export async function checkServerVersion(fetchImpl: typeof fetch = fetch): Promise<VersionVerdict> {
  const client = CLIENT_VERSION;
  let res: Response;
  try {
    res = await fetchImpl(HEALTH_PATH, { headers: { Accept: 'application/json' } });
  } catch {
    // the server is not there at all: that is a different answer from "it is there and it is another build"
    return { state: 'unreachable', client, reason: 'network' };
  }
  let body: any = null;
  try {
    body = await res.json();
  } catch {
    body = null;
  }
  // A 503 (database unreachable) still carries the version: the build is known even while the data is not, so the
  // version question is answered and the ordinary "database is down" path answers the rest.
  const server = typeof body?.version === 'string' ? body.version.trim() : '';
  if (!server) return { state: 'mismatch', client, server: null };
  return server === client ? { state: 'ok', client, server } : { state: 'mismatch', client, server };
}

/** One sentence a cashier can act on. It names both builds, because "there is a mismatch" alone leaves support guessing. */
export function versionBlockText(v: VersionVerdict): { ar: string; en: string } {
  if (v.state === 'unreachable') {
    return {
      ar: `مش قادر أوصل للسيرفر. اتأكد إن السيرفر شغّال والجهاز على الشبكة، وبعدين جرّب تاني. (إصدار البرنامج على الجهاز ده: ${v.client})`,
      en: `Cannot reach the server. Check that it is running and this device is on the network, then try again. (This device runs ${v.client}.)`,
    };
  }
  if (v.state === 'mismatch' && !v.server) {
    return {
      ar: `السيرفر مش بيقول إصداره، فمش ممكن نتأكد إنه نفس إصدار البرنامج اللي على الجهاز ده (${v.client}). مش هينفع تشتغل عليه. كلّم مسؤول النظام.`,
      en: `The server does not say which version it is, so there is no way to know it matches this device (${v.client}). Do not work on it. Ask the system administrator.`,
    };
  }
  const server = v.state === 'mismatch' ? v.server : '';
  return {
    ar: `مش هينفع تشتغل على السيرفر ده: إصدار البرنامج على الجهاز ده ${v.client}، وإصدار السيرفر ${server}. لازم الاتنين يبقوا نفس الإصدار، وإلا البيعة هترجع خطأ. كلّم مسؤول النظام يحدّث اللي فيهم الإصدار الأقدم.`,
    en: `Do not work on this server: this device runs ${v.client} and the server runs ${server}. Both have to be the same version or the sale is refused. Ask the system administrator to update whichever is older.`,
  };
}

export type GateState = 'idle' | 'checking' | 'ok' | 'blocked';

let state: GateState = 'idle';
let lastVerdict: VersionVerdict | null = null;

export function serverGateState(): GateState {
  return state;
}

export function serverGateVerdict(): VersionVerdict | null {
  return lastVerdict;
}

/** The check has started: writes wait for it instead of racing it. */
export function markGateChecking() {
  state = 'checking';
  lastVerdict = null;
}

export function settleGate(v: VersionVerdict) {
  lastVerdict = v;
  state = v.state === 'ok' ? 'ok' : 'blocked';
}

/** Only tests and a fresh sign-in use this; the app marks the gate checking as it mounts. */
export function resetGate() {
  state = 'idle';
  lastVerdict = null;
}

/**
 * What a write gets instead of being sent, or null when the gate allows it.
 *
 * `idle` allows writes on purpose: that is a page rendered outside the app shell (a component test, a screen
 * mounted on its own). The app itself marks the gate `checking` before anything renders, so a till never reaches
 * this with `idle`.
 */
export function writeRefusal(): { ar: string; en: string } | null {
  if (state === 'ok' || state === 'idle') return null;
  if (state === 'checking' || !lastVerdict) {
    return {
      ar: 'لسه بنتأكد من إصدار السيرفر قبل ما نبدأ. استنى لحظة وجرّب تاني.',
      en: 'Still checking the server version. Wait a moment and try again.',
    };
  }
  return versionBlockText(lastVerdict);
}
