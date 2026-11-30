import type { UpdateInstaller } from './installer';
/**
 * Looks for an update once after startup and then every few hours, without downloading anything.
 * A pharmacy leaves the till open for days, so one check per launch would miss the update; nothing
 * here restarts or downloads, it only tells the user an update exists. The same version is
 * announced once per run.
 */
export function startUpdateWatcher(deps: {
  installer: Pick<UpdateInstaller, 'check' | 'getState'>;
  onAvailable: (version: string) => void;
  log: (message: string) => void;
  delayMs?: number;
  everyMs?: number;
}): () => void {
  const delayMs = deps.delayMs ?? 30_000;
  const everyMs = deps.everyMs ?? 6 * 60 * 60 * 1000;
  let announced: string | undefined;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let stopped = false;

  const run = async () => {
    if (stopped) return;
    const current = deps.installer.getState().state;
    // Never interrupt a check, a download or a finished download waiting for its restart.
    if (current !== 'checking' && current !== 'downloading' && current !== 'downloaded') {
      const state = await deps.installer.check();
      if (state.state === 'available' && state.version && state.version !== announced) {
        announced = state.version;
        try {
          deps.onAvailable(state.version);
        } catch (err: unknown) {
          deps.log(`Update notification failed: ${err instanceof Error ? err.message : String(err)}`);
        }
      }
    }
    if (!stopped) timer = setTimeout(() => void run(), everyMs);
  };

  timer = setTimeout(() => void run(), delayMs);
  return () => {
    stopped = true;
    if (timer) clearTimeout(timer);
  };
}
