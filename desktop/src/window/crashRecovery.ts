/**
 * Keeps the till usable when the window's renderer dies or hangs.
 *
 * A renderer crash (out of memory, GPU driver, killed by an antivirus) leaves a white window. The pharmacist should
 * not have to find the tray icon and restart the app, so the page is reloaded; the web app keeps its drafts and the
 * engine is a separate process, so nothing in the database is touched. If the page keeps crashing right after each
 * reload the loop stops and the window is left alone, so the log shows the cause instead of a reload storm.
 */

export interface CrashableContents {
  on(event: 'render-process-gone', listener: (e: unknown, details: { reason: string; exitCode: number }) => void): unknown;
  on(event: 'unresponsive' | 'responsive', listener: () => void): unknown;
  reload(): void;
  isDestroyed?(): boolean;
}

export interface CrashRecoveryOptions {
  log: (message: string) => void;
  /** Reloads allowed inside `windowMs` before giving up. */
  maxReloads?: number;
  windowMs?: number;
  now?: () => number;
  /** Called once when the reload limit is hit. */
  onGiveUp?: () => void;
}

export function installCrashRecovery(contents: CrashableContents, options: CrashRecoveryOptions): void {
  const maxReloads = options.maxReloads ?? 3;
  const windowMs = options.windowMs ?? 60_000;
  const now = options.now ?? Date.now;
  let reloads: number[] = [];

  contents.on('render-process-gone', (_event, details) => {
    // "clean-exit" is a normal close; "killed" during app quit is expected too.
    if (details.reason === 'clean-exit') return;
    const t = now();
    reloads = reloads.filter((at) => t - at < windowMs);
    options.log(`Window renderer gone: reason=${details.reason} exitCode=${details.exitCode}`);
    if (reloads.length >= maxReloads) {
      options.log(`Window renderer keeps crashing (${reloads.length} reloads in ${Math.round(windowMs / 1000)}s); not reloading again`);
      options.onGiveUp?.();
      return;
    }
    reloads.push(t);
    if (contents.isDestroyed?.()) return;
    try {
      contents.reload();
    } catch (err: unknown) {
      options.log(`Reload after renderer crash failed: ${err instanceof Error ? err.message : String(err)}`);
    }
  });

  contents.on('unresponsive', () => options.log('Window is not responding'));
  contents.on('responsive', () => options.log('Window is responding again'));
}

/** Logs errors that would otherwise show a raw crash dialog or vanish; the app keeps running. */
export function installProcessGuards(
  proc: Pick<NodeJS.Process, 'on'>,
  log: (message: string) => void,
  onError?: (error: unknown) => void,
): void {
  proc.on('uncaughtException', (err: Error) => {
    log(`Uncaught exception: ${err?.stack ?? String(err)}`);
    onError?.(err);
  });
  proc.on('unhandledRejection', (reason: unknown) => {
    log(`Unhandled rejection: ${reason instanceof Error ? reason.stack ?? reason.message : String(reason)}`);
    onError?.(reason);
  });
}
