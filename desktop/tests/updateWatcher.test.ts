import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { startUpdateWatcher } from '../src/updater/watcher';
import type { DesktopUpdateState } from '../src/shared/types';

function fakeInstaller(states: DesktopUpdateState[]) {
  let i = 0;
  return {
    check: vi.fn(async () => states[Math.min(i++, states.length - 1)]),
    getState: vi.fn(() => states[0]),
  };
}

describe('startUpdateWatcher', () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it('waits before the first check and does not check during a download', async () => {
    const installer = fakeInstaller([{ state: 'downloading', currentVersion: '2.0.0', version: '2.1.0', percent: 30 }]);
    const onAvailable = vi.fn();
    const stop = startUpdateWatcher({ installer, onAvailable, log: () => {}, delayMs: 1000, everyMs: 5000 });

    expect(installer.check).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1000);
    expect(installer.check).not.toHaveBeenCalled();
    stop();
  });

  it('announces a new version once and keeps looking', async () => {
    const installer = fakeInstaller([{ state: 'idle', currentVersion: '2.0.0' }, { state: 'available', currentVersion: '2.0.0', version: '2.1.0' }]);
    const onAvailable = vi.fn();
    const stop = startUpdateWatcher({ installer, onAvailable, log: () => {}, delayMs: 1000, everyMs: 5000 });

    // first check finds nothing, the second finds 2.1.0
    await vi.advanceTimersByTimeAsync(1000);
    expect(onAvailable).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(5000);
    expect(onAvailable).toHaveBeenCalledWith('2.1.0');
    await vi.advanceTimersByTimeAsync(5000);
    expect(onAvailable).toHaveBeenCalledTimes(1);
    expect(installer.check).toHaveBeenCalledTimes(3);
    stop();
  });

  it('says nothing when there is no update, and stops when asked', async () => {
    const installer = fakeInstaller([{ state: 'none', currentVersion: '2.0.0' }]);
    const onAvailable = vi.fn();
    const stop = startUpdateWatcher({ installer, onAvailable, log: () => {}, delayMs: 10, everyMs: 1000 });
    await vi.advanceTimersByTimeAsync(10);
    expect(onAvailable).not.toHaveBeenCalled();
    stop();
    await vi.advanceTimersByTimeAsync(5000);
    expect(installer.check).toHaveBeenCalledTimes(1);
  });

  it('keeps the app alive when the notification itself fails', async () => {
    const installer = fakeInstaller([{ state: 'available', currentVersion: '2.0.0', version: '2.1.0' }]);
    const logs: string[] = [];
    const stop = startUpdateWatcher({
      installer,
      onAvailable: () => {
        throw new Error('no notifications');
      },
      log: (m) => logs.push(m),
      delayMs: 10,
      everyMs: 1000,
    });
    await vi.advanceTimersByTimeAsync(10);
    expect(logs.join('\n')).toMatch(/Update notification failed: no notifications/);
    stop();
  });
});
