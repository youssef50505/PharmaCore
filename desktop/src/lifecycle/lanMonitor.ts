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

/** What the gate needs from the window: the page it shows now, and the two pages it may swap in. */
export interface GateWindow {
  readonly currentUrl: string;
  loadVersionMismatch(serverVersion: string | null, clientVersion: string): Promise<void>;
  loadApp(loopbackPort: number): Promise<void>;
}

export interface LanGateOptions {
  getTarget: () => string;
  appVersion: string;
  getWindow: () => GateWindow | null;
  getLoopbackPort: () => number;
}

const ON_VERSION_PAGE = /version-mismatch\.html$/;

/**
 * The LAN server watch with the version rule attached. The monitor is told this build's version, so a server on
 * another one is refused instead of accepted; and a terminal that is already running reacts the same way - a
 * server that changes build under it swaps the selling screen for the version page, and coming back to this build
 * puts the app back.
 */
export function createLanGate(opts: LanGateOptions): ServerMonitor {
  const monitor = new ServerMonitor({ getTarget: opts.getTarget, clientVersion: opts.appVersion });
  monitor.on('change', (snap: ServerSnapshot) => {
    const win = opts.getWindow();
    if (!win) return;
    const showing = win.currentUrl;
    if (snap.state === 'version_mismatch') {
      if (!ON_VERSION_PAGE.test(showing)) void win.loadVersionMismatch(snap.serverVersion, snap.clientVersion);
    } else if (snap.state === 'online' && ON_VERSION_PAGE.test(showing)) {
      void win.loadApp(opts.getLoopbackPort());
    }
  });
  return monitor;
}
