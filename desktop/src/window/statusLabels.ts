import { DesktopEngineStatus } from '../shared/types';

const MAX_DETAIL_CHARS = 120;

function shorten(text: string): string {
  const oneLine = text.replace(/\s+/g, ' ').trim();
  return oneLine.length > MAX_DETAIL_CHARS ? `${oneLine.slice(0, MAX_DETAIL_CHARS - 1)}…` : oneLine;
}

/** Tray menu line for the engine state. Pure so it can be tested without Electron. */
export function formatStatusLabel(status: DesktopEngineStatus): string {
  switch (status.state) {
    case 'running':
      return `المحرك يعمل / Engine: Running (PID ${status.pid ?? '-'})`;
    case 'lan':
      return `وضع الشبكة / Mode: LAN (${status.apiUrl})`;
    case 'starting':
      return 'جاري التشغيل / Engine: Starting...';
    case 'restarting':
      return `إعادة تشغيل / Engine: Restarting (#${status.restarts})`;
    case 'error':
      return 'خطأ في المحرك / Engine: Error';
    default:
      return 'متوقف / Engine: Stopped';
  }
}

/** Second tray line that says why the engine is down, so the user does not have to open the logs to learn it. */
export function formatErrorDetail(status: DesktopEngineStatus): string | null {
  if (status.state !== 'error' || !status.lastError) return null;
  return shorten(status.lastError);
}

export interface EngineAlert {
  title: string;
  body: string;
}

/**
 * Decides whether a status change deserves a desktop notification. The window can be hidden in the tray, so a
 * dead engine would otherwise go unnoticed until the next sale fails. Fires once per entry into the error state.
 */
export function engineAlertFor(previous: DesktopEngineStatus['state'] | null, status: DesktopEngineStatus): EngineAlert | null {
  if (status.state !== 'error' || previous === 'error') return null;
  return {
    title: 'محرك فارما كور توقف / PharmaCore engine stopped',
    body: formatErrorDetail(status) ?? 'افتح التطبيق للمحاولة من جديد / Open the app to retry',
  };
}

/** Remembers the previous state so each status update can be turned into at most one alert. */
export function createAlertTracker(): (status: DesktopEngineStatus) => EngineAlert | null {
  let previous: DesktopEngineStatus['state'] | null = null;
  return (status) => {
    const alert = engineAlertFor(previous, status);
    previous = status.state;
    return alert;
  };
}
