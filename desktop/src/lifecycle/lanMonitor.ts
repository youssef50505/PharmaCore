import { DesktopEngineStatus } from '../shared/types';
import { ServerMonitor, type ServerSnapshot } from '../server/serverMonitor';

export interface MonitorLike {
  start(): void;
  stop(): void;
  checkNow(): Promise<unknown>;
}

/**
 * Keeps the LAN server monitor in step with the engine status: it runs only while this PC is a terminal
 * (status `lan`) and stops in local mode, on errors, and when stopped. A repeated `lan` status (the server
 * address may have changed) triggers one fresh check.
 */
export function followEngineStatus(monitor: MonitorLike | null): (status: DesktopEngineStatus) => void {
  return (status) => {
    if (!monitor) return;
    if (status.state === 'lan') {
      monitor.start();
      void monitor.checkNow();
    } else {
      monitor.stop();
    }
  };
}

export interface LanGateOptions {
  getTarget: () => string;
  appVersion: string;
  log?: (message: string) => void;
}

/**
 * The LAN server watch with the version rule attached. The monitor is told this build's version, so a server on
 * another `major.minor` is refused instead of accepted.
 *
 * It never touches the window. A mismatch used to swap the selling screen for a version page, which also closed
 * settings, reports and support on a shop that was otherwise working; the refusal now happens at the one place a
 * cashier write passes through (server/loopback.ts), so the app stays usable and the till stays closed.
 */
export function createLanGate(opts: LanGateOptions): ServerMonitor {
  const monitor = new ServerMonitor({ getTarget: opts.getTarget, clientVersion: opts.appVersion });
  monitor.on('change', (snap: ServerSnapshot) => {
    if (!opts.log) return;
    if (snap.state === 'version_mismatch') opts.log(`LAN version mismatch: ${snap.detail}`);
    // allowed, but written down: the pair of numbers is what a support call needs
    if (snap.state === 'version_note') opts.log(`LAN version note: ${snap.detail}`);
    else if (snap.versionVerdict === 'patch' || snap.versionVerdict === 'unknown') opts.log(`LAN version note: ${snap.detail}`);
  });
  return monitor;
}
