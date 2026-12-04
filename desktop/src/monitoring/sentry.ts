/**
 * Optional crash reporting for the desktop shell (Electron main process).
 *
 * Off unless PHARMACORE_SENTRY_DSN is set: the SDK is not even loaded, so a pharmacy that never turns this on sends
 * nothing and pays nothing. When it is on, the report is built by an allow-list in `scrubEvent` instead of trusting
 * the SDK's own event: the exception type, the app-relative stack frames, the level, the release and the environment.
 * Messages, log text, file paths outside the app, local variables, breadcrumbs, the Windows user name and the host
 * name never leave the PC. See docs/monitoring-sentry.md.
 */

export const REDACTED = '[redacted]';

const DSN_ENV = 'PHARMACORE_SENTRY_DSN';
const ENVIRONMENT_ENV = 'PHARMACORE_SENTRY_ENVIRONMENT';

/** Set by the engine's own reporting too, so one DSN turns on everything the owner runs. */
export function readDsn(env: NodeJS.ProcessEnv = process.env): string {
  const raw = (env[DSN_ENV] ?? '').trim();
  // A DSN without a public key or a project id is a typo, not a switch; treat it as off instead of failing at send time.
  if (!/^https?:\/\/[^@/\s]+@[^/\s]+\/\d+$/.test(raw)) return '';
  return raw;
}

export function readEnvironment(env: NodeJS.ProcessEnv = process.env): string {
  return (env[ENVIRONMENT_ENV] ?? '').trim() || 'production';
}

function maskNumbers(value: string): string {
  return value.replace(/\d+/g, 'N');
}

/** Keeps `app.asar/dist/main.js` and drops the install path, which carries the Windows user name. */
function relativeFramePath(raw: string): string {
  const path = String(raw ?? '').replace(/\\/g, '/');
  // Node's own frames carry no file path, so the name is the whole path.
  if (path.startsWith('node:')) return path;
  for (const marker of ['app.asar/', 'resources/', 'dist/']) {
    const at = path.lastIndexOf(marker);
    if (at >= 0) return path.slice(at + marker.length);
  }
  const parts = path.split('/');
  return parts[parts.length - 1] ?? '';
}

function safeFrames(stacktrace: any): any[] {
  const frames = Array.isArray(stacktrace?.frames) ? stacktrace.frames : [];
  return frames.slice(-30).map((frame: any) => ({
    filename: relativeFramePath(frame?.filename),
    function: String(frame?.function ?? '').slice(0, 120),
    lineno: Number.isFinite(Number(frame?.lineno)) ? Number(frame.lineno) : undefined,
    in_app: Boolean(frame?.in_app),
  }));
}

function safeException(value: any): any[] {
  const values = Array.isArray(value) ? value : [];
  return values.slice(0, 5).map((entry: any) => ({
    type: String(entry?.type ?? 'Error').slice(0, 120),
    // The message can hold a customer name, a phone number or an amount.
    value: REDACTED,
    stacktrace: { frames: safeFrames(entry?.stacktrace) },
  }));
}

/**
 * Rebuilds the event from the fields we allow. Anything not named here is dropped, including fields a future SDK
 * version adds, which is why this is an allow-list and not a list of deletions.
 */
export function scrubEvent(event: any): any {
  const out: any = {
    event_id: event?.event_id,
    timestamp: event?.timestamp,
    platform: event?.platform ?? 'node',
    level: event?.level ?? 'error',
    release: event?.release,
    environment: event?.environment,
    server_name: 'pharmacore',
    sdk: event?.sdk ? { name: String(event.sdk.name ?? ''), version: String(event.sdk.version ?? '') } : undefined,
  };
  const exception = safeException(event?.exception?.values);
  if (exception.length > 0) out.exception = { values: exception };
  // Sentry needs a message to group events by; it is the exception type, never the text.
  if (event?.message) out.message = REDACTED;
  if (event?.transaction) out.transaction = maskNumbers(String(event.transaction)).slice(0, 200);
  const contexts: any = {};
  if (event?.contexts?.runtime?.name) {
    contexts.runtime = { name: String(event.contexts.runtime.name), version: String(event.contexts.runtime.version ?? '') };
  }
  if (event?.contexts?.os?.name) {
    contexts.os = { name: String(event.contexts.os.name), version: String(event.contexts.os.version ?? '') };
  }
  if (Object.keys(contexts).length > 0) out.contexts = contexts;
  return out;
}

let sdk: any = null;

/** True once the SDK module was actually loaded, so a test can prove it is not loaded without a DSN. */
export function isSdkLoaded(): boolean {
  return sdk !== null;
}

export interface InitOptions {
  version: string;
  env?: NodeJS.ProcessEnv;
  log?: (message: string) => void;
  /** Test seam: an SDK transport that captures instead of sending. */
  transport?: any;
}

/** Returns true when reporting is on. Never throws: a broken setup must not stop the app from starting. */
export async function initDesktopMonitoring(options: InitOptions): Promise<boolean> {
  const env = options.env ?? process.env;
  const log = options.log ?? (() => {});
  const dsn = readDsn(env);
  if (!dsn) return false;
  try {
    const Sentry = await import('./sdk.js');
    Sentry.init({
      dsn,
      release: `pharmacore-desktop@${options.version}`,
      environment: readEnvironment(env),
      // Everything Sentry would collect on its own is off; the event is rebuilt by scrubEvent.
      defaultIntegrations: false,
      tracesSampleRate: 0,
      sendClientReports: false,
      maxBreadcrumbs: 0,
      attachStacktrace: false,
      maxValueLength: 0,
      transport: options.transport,
      beforeSend: (event: any) => scrubEvent(event),
    });
    sdk = Sentry;
    log('error reporting to Sentry is ON (no patient or sales data is sent; see docs/monitoring-sentry.md)');
    return true;
  } catch (err: unknown) {
    log(`error reporting could not start; the app runs without it (${err instanceof Error ? err.message : String(err)})`);
    return false;
  }
}

export function captureException(error: unknown): void {
  if (!sdk) return;
  try {
    sdk.captureException(error);
  } catch {
    // Reporting must never be the reason something else fails.
  }
}

/** Test seam. */
export function __resetMonitoringForTests(): void {
  sdk = null;
}
