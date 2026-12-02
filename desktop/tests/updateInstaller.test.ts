import { describe, expect, it, vi } from 'vitest';
import type { DesktopUpdateState } from '../src/shared/types';
import { classifyUpdateError, isNewerVersion, releaseNotesToText, UpdateInstaller, type UpdaterLike } from '../src/updater/installer';

const FEED = 'https://example.test/releases/latest/download';

class FakeUpdater implements UpdaterLike {
  autoDownload = true;
  autoInstallOnAppQuit = true;
  allowPrerelease = false;
  feed: { provider: 'generic'; url: string; channel?: string } | null = null;
  quitArgs: Array<[boolean | undefined, boolean | undefined]> = [];
  downloads = 0;
  private listeners = new Map<string, Array<(payload: unknown) => void>>();
  constructor(
    private readonly result: { version: string; releaseNotes?: unknown } | null,
    private readonly failCheck?: Error,
    private readonly failDownload?: Error,
  ) {}

  setFeedURL(options: { provider: 'generic'; url: string; channel?: string }): void {
    this.feed = options;
  }
  async checkForUpdates(): Promise<{ updateInfo: { version: string; releaseNotes?: unknown } } | null> {
    if (this.failCheck) throw this.failCheck;
    return this.result ? { updateInfo: this.result } : null;
  }
  async downloadUpdate(): Promise<unknown> {
    this.downloads += 1;
    if (this.failDownload) throw this.failDownload;
    this.emit('download-progress', { percent: 42.4 });
    this.emit('download-progress', { percent: 100 });
    return null;
  }
  quitAndInstall(isSilent?: boolean, isForceRunAfter?: boolean): void {
    this.quitArgs.push([isSilent, isForceRunAfter]);
  }
  on(event: string, listener: (payload: never) => void): unknown {
    const list = this.listeners.get(event) ?? [];
    list.push(listener as (payload: unknown) => void);
    this.listeners.set(event, list);
    return this;
  }
  emit(event: string, payload: unknown): void {
    for (const listener of this.listeners.get(event) ?? []) listener(payload);
  }
}

function make(updater: UpdaterLike | null, overrides: Partial<{ isPackaged: boolean; currentVersion: string; beforeInstall: () => Promise<unknown> }> = {}) {
  const states: DesktopUpdateState[] = [];
  const logs: string[] = [];
  const installer = new UpdateInstaller({
    updater,
    currentVersion: overrides.currentVersion ?? '1.4.0',
    isPackaged: overrides.isPackaged ?? true,
    getFeedUrl: () => FEED,
    beforeInstall: overrides.beforeInstall,
    onState: (s) => states.push(s),
    log: (m) => logs.push(m),
  });
  return { installer, states, logs };
}

describe('UpdateInstaller', () => {
  it('checks the configured feed and reports an available update with plain-text notes', async () => {
    const updater = new FakeUpdater({ version: '1.5.0', releaseNotes: '<p>Faster startup</p><ul><li>Fix printing</li></ul>' });
    const { installer } = make(updater);
    const state = await installer.check();
    expect(updater.feed).toEqual({ provider: 'generic', url: FEED, channel: 'latest' });
    expect(state.state).toBe('available');
    expect(state.version).toBe('1.5.0');
    expect(state.notes).toBe('Faster startup\nFix printing');
  });

  it('turns off auto download and auto install so a till never restarts mid-sale', () => {
    const updater = new FakeUpdater(null);
    make(updater);
    expect(updater.autoDownload).toBe(false);
    expect(updater.autoInstallOnAppQuit).toBe(false);
  });

  it('only accepts pre-releases when the running version is itself a pre-release', () => {
    const stable = new FakeUpdater(null);
    make(stable);
    expect(stable.allowPrerelease).toBe(false);
    const rc = new FakeUpdater(null);
    make(rc, { currentVersion: '1.5.0-rc1' });
    expect(rc.allowPrerelease).toBe(true);
  });

  it('reports none when the feed has the same version', async () => {
    const updater = new FakeUpdater({ version: '1.4.0' });
    const { installer } = make(updater);
    expect((await installer.check()).state).toBe('none');
  });

  it('never offers an older release as an update (rolled-back or deleted release)', async () => {
    const { installer } = make(new FakeUpdater({ version: '1.3.9' }));
    expect((await installer.check()).state).toBe('none');
  });

  it('compares versions numerically, not as text', () => {
    expect(isNewerVersion('1.10.0', '1.9.0')).toBe(true);
    expect(isNewerVersion('1.9.0', '1.10.0')).toBe(false);
    expect(isNewerVersion('2.0.4', '2.0.4')).toBe(false);
    expect(isNewerVersion('2.0.4', '2.0.4-rc.1')).toBe(true);
    expect(isNewerVersion('2.0.4-rc.1', '2.0.4')).toBe(false);
    expect(isNewerVersion('v2.1', '2.0.9')).toBe(true);
    // prerelease ordering matches the menu check (compareSemver): rc10 is newer than rc2
    expect(isNewerVersion('2.0.4-rc10', '2.0.4-rc2')).toBe(true);
    expect(isNewerVersion('2.0.4-rc2', '2.0.4-rc10')).toBe(false);
    expect(isNewerVersion('2.0.4-rc.2', '2.0.4-rc.1')).toBe(true);
    expect(isNewerVersion('2.0.4-beta', '2.0.4-beta')).toBe(false);
  });

  it('reports none when the feed answers without an update', async () => {
    const { installer } = make(new FakeUpdater(null));
    expect((await installer.check()).state).toBe('none');
  });

  it('refuses to check from a development run', async () => {
    const updater = new FakeUpdater({ version: '1.5.0' });
    const { installer, logs } = make(updater, { isPackaged: false });
    const state = await installer.check();
    expect(state.state).toBe('error');
    expect(state.error).toMatch(/installed app only/);
    expect(updater.feed).toBeNull();
    expect(logs.join('\n')).toMatch(/Update failed/);
  });

  it('surfaces a failed check as an error state instead of throwing', async () => {
    const { installer } = make(new FakeUpdater(null, new Error('offline')));
    const state = await installer.check();
    expect(state.state).toBe('error');
    expect(state.error).toBe('offline');
    expect(state.errorCode).toBe('offline');
  });

  it('downloads only after an update is available and reports progress', async () => {
    const updater = new FakeUpdater({ version: '1.5.0' });
    const { installer, states } = make(updater);
    expect((await installer.download()).state).toBe('idle');
    expect(updater.downloads).toBe(0);

    await installer.check();
    const state = await installer.download();
    expect(updater.downloads).toBe(1);
    expect(state.state).toBe('downloaded');
    expect(state.percent).toBe(100);
    expect(state.version).toBe('1.5.0');
    expect(states.map((s) => s.state)).toEqual(['checking', 'available', 'downloading', 'downloading', 'downloading', 'downloaded']);
  });

  it('keeps the version so a failed download can be retried', async () => {
    const updater = new FakeUpdater({ version: '1.5.0' }, undefined, new Error('connection reset'));
    const { installer } = make(updater);
    await installer.check();
    const state = await installer.download();
    expect(state.state).toBe('error');
    expect(state.version).toBe('1.5.0');
    expect(state.error).toBe('connection reset');
    expect(state.errorCode).toBe('offline');
  });

  it('installs only after a finished download, taking a backup first', async () => {
    const updater = new FakeUpdater({ version: '1.5.0' });
    const beforeInstall = vi.fn(async () => null);
    const { installer } = make(updater, { beforeInstall });

    expect(await installer.install()).toEqual({ ok: false, error: 'No downloaded update to install' });
    expect(updater.quitArgs).toEqual([]);

    await installer.check();
    expect(await installer.install()).toEqual({ ok: false, error: 'No downloaded update to install' });
    expect(updater.quitArgs).toEqual([]);

    await installer.download();
    expect(await installer.install()).toEqual({ ok: true });
    expect(beforeInstall).toHaveBeenCalledTimes(1);
    expect(updater.quitArgs).toEqual([[true, true]]);
  });

  it('still installs when the backup before the update fails', async () => {
    const updater = new FakeUpdater({ version: '1.5.0' });
    const beforeInstall = vi.fn(async () => {
      throw new Error('disk full');
    });
    const { installer, logs } = make(updater, { beforeInstall });
    await installer.check();
    await installer.download();
    expect(await installer.install()).toEqual({ ok: true });
    expect(updater.quitArgs).toEqual([[true, true]]);
    expect(logs.join('\n')).toMatch(/Backup before update failed/);
  });

  it('keeps a copy of the state so callers cannot mutate it', () => {
    const { installer } = make(new FakeUpdater(null));
    const state = installer.getState();
    state.state = 'downloaded';
    expect(installer.getState().state).toBe('idle');
  });
});

describe('classifyUpdateError', () => {
  it('classifies the development-run guard', () => {
    expect(classifyUpdateError('Updates can be installed from the installed app only (this is a development run).')).toBe('dev-mode');
  });

  it('classifies network failures', () => {
    expect(classifyUpdateError('Error: net::ERR_INTERNET_DISCONNECTED')).toBe('offline');
    expect(classifyUpdateError('getaddrinfo ENOTFOUND github.com')).toBe('offline');
    expect(classifyUpdateError('request ETIMEDOUT')).toBe('offline');
  });

  it('classifies feed problems', () => {
    expect(classifyUpdateError('Cannot find latest.yml in the latest release artifacts: 404 Not Found')).toBe('feed');
  });

  it('falls back to unknown', () => {
    expect(classifyUpdateError('something odd happened')).toBe('unknown');
  });
});

describe('releaseNotesToText', () => {
  it('joins a list of per-version notes', () => {
    expect(releaseNotesToText([{ version: '1.5.0', note: 'Faster startup' }, { version: '1.4.1', note: 'Fix printing' }])).toBe(
      'Faster startup\n\nFix printing',
    );
  });

  it('strips tags, decodes entities and keeps line breaks', () => {
    expect(releaseNotesToText('<h2>1.5.0</h2><p>Faster&nbsp;startup &amp; fixes<br/>Printing</p>')).toBe('1.5.0\nFaster startup & fixes\nPrinting');
  });

  it('returns undefined for empty notes', () => {
    expect(releaseNotesToText(undefined)).toBeUndefined();
    expect(releaseNotesToText('')).toBeUndefined();
    expect(releaseNotesToText([])).toBeUndefined();
  });

  it('caps very long notes', () => {
    expect(releaseNotesToText('x'.repeat(5000))?.length).toBe(4000);
  });
});
