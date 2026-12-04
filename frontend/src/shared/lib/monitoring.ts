/**
 * Reports a crash in the page to the engine, which decides what leaves the PC.
 *
 * The page never talks to Sentry itself: the engine holds the DSN and rebuilds every report from its allow-list, so a
 * patient name or a phone number inside an error message cannot be sent anywhere. With error reporting off the engine
 * answers 204 and nothing happens. See docs/monitoring-sentry.md.
 *
 * What is sent: the exception type, the code location of each frame, and the route. Never the message, never a form
 * value, never a token.
 */

const ENDPOINT = '/api/monitoring/client-event';
const MAX_REPORTS_PER_PAGE = 10;
const MAX_FRAMES = 20;
const FRAME_LINE = /^\s*at\s+(?:(.*?)\s+\()?(.+?):(\d+):(\d+)\)?\s*$/;

export interface ClientFrame {
  filename: string;
  function: string;
  lineno?: number;
}

export interface ClientReport {
  type: string;
  frames: ClientFrame[];
  route: string;
  level: 'error' | 'warning' | 'info';
}

/** Turns a V8 stack (`at renderSale (http://host/assets/index.js:1:2)`) into the frames the engine accepts. */
export function parseStack(stack: string): ClientFrame[] {
  const frames: ClientFrame[] = [];
  for (const line of String(stack || '').split('\n')) {
    const match = FRAME_LINE.exec(line);
    if (!match) continue;
    frames.push({ filename: match[2].slice(0, 300), function: (match[1] || '').slice(0, 120), lineno: Number(match[3]) });
    if (frames.length >= MAX_FRAMES) break;
  }
  return frames;
}

let sent = 0;
const seen = new Set<string>();

/** Test seam: the counter and the de-duplication set are per page load. */
export function resetClientMonitoring(): void {
  sent = 0;
  seen.clear();
}

export function buildReport(error: unknown, route: string): ClientReport {
  const err = error instanceof Error ? error : new Error(String(error));
  return {
    type: (err.name || 'Error').slice(0, 120),
    frames: parseStack(err.stack || ''),
    route: String(route || '').split('?')[0].slice(0, 200),
    level: 'error',
  };
}

/** Fire-and-forget. A page that is already broken must not be broken further by its own error reporting. */
export function reportError(error: unknown, fetcher: typeof fetch = fetch): void {
  if (sent >= MAX_REPORTS_PER_PAGE) return;
  const route = typeof location !== 'undefined' ? location.pathname : '';
  const report = buildReport(error, route);
  const key = `${report.type}|${report.frames[0]?.filename ?? ''}:${report.frames[0]?.lineno ?? 0}`;
  if (seen.has(key)) return;
  seen.add(key);
  sent += 1;
  try {
    void fetcher(ENDPOINT, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(report),
      keepalive: true,
    })?.catch?.(() => {});
  } catch {
    // Never let the reporter throw into the page.
  }
}

/** Watches uncaught errors and unhandled rejections. Returns a function that stops watching. */
export function startClientMonitoring(target: Window = window, fetcher: typeof fetch = fetch): () => void {
  const onError = (event: Event) => {
    const error = (event as ErrorEvent).error;
    if (error) reportError(error, fetcher);
  };
  const onRejection = (event: Event) => reportError((event as PromiseRejectionEvent).reason, fetcher);
  target.addEventListener('error', onError);
  target.addEventListener('unhandledrejection', onRejection);
  return () => {
    target.removeEventListener('error', onError);
    target.removeEventListener('unhandledrejection', onRejection);
  };
}
