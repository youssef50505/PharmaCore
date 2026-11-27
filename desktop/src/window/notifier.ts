import { Notification } from 'electron';
import { DesktopEngineStatus } from '../shared/types';
import { createAlertTracker } from './statusLabels';

/** Returns a status listener that shows a native notification when the engine falls into the error state. */
export function createEngineAlertHandler(onClick: () => void): (status: DesktopEngineStatus) => void {
  const track = createAlertTracker();
  return (status) => {
    const alert = track(status);
    if (!alert) return;
    try {
      if (!Notification.isSupported()) return;
      const n = new Notification({ title: alert.title, body: alert.body });
      n.on('click', onClick);
      n.show();
    } catch {
      // A notification must never break engine supervision.
    }
  };
}
