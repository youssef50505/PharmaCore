import { DesktopEngineStatus } from '../shared/types';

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
