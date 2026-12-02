import type { DesktopUpdateState, UpdateErrorCode } from '../shared/types';

/**
 * Download and install updates from inside the app (check, download with progress, restart to update).
 * The feed is the GitHub release `latest.yml` written by electron-builder (see electron-builder.config.cjs); the
 * packages are verified against the sha512 in that file by electron-updater. Builds are unsigned for now, so
 * Windows SmartScreen warns on the first install; the in-app update itself does not need a signature.
 *
 * Nothing here touches the database. The engine's safe_upgrade takes its own backup before migrations on the
 * next start, and `beforeInstall` lets the app take one more backup before it quits for the installer.
 */

export interface UpdaterLike {
  autoDownload: boolean;
  autoInstallOnAppQuit: boolean;
  allowPrerelease: boolean;
  setFeedURL(options: { provider: 'generic'; url: string; channel?: string }): void;
  checkForUpdates(): Promise<{ isUpdateAvailable?: boolean; updateInfo: { version: string; releaseNotes?: unknown } } | null>;
  downloadUpdate(): Promise<unknown>;
  quitAndInstall(isSilent?: boolean, isForceRunAfter?: boolean): void;
  on(event: 'download-progress', listener: (p: { percent: number }) => void): unknown;
  on(event: 'error', listener: (e: Error) => void): unknown;
}

export interface UpdateInstallerOptions {
  updater: UpdaterLike | null;
  currentVersion: string;
  isPackaged: boolean;
  getFeedUrl: () => string;
  /** Runs before the app quits for the installer (take a backup). A failure is logged and does not block the update. */
  beforeInstall?: () => Promise<unknown>;
  onState: (state: DesktopUpdateState) => void;
  log: (message: string) => void;
}

/** Release notes arrive as html or as a list of {version, note}; the UI shows plain text. */
export function releaseNotesToText(notes: unknown): string | undefined {
  let raw = '';
  if (typeof notes === 'string') raw = notes;
  else if (Array.isArray(notes)) {
    raw = notes
      .map((n) => (n && typeof n === 'object' && typeof (n as { note?: unknown }).note === 'string' ? (n as { note: string }).note : ''))
      .filter(Boolean)
      .join('\n\n');
  }
  // Entities are decoded BEFORE tags are stripped, with &amp; decoded LAST so '&amp;lt;'
  // stays the literal text '&lt;' and can never double-unescape into '<'. Decoding first
  // also means encoded tags ('&lt;script&gt;') are stripped, not turned into live markup.
  let text = raw
    .replace(/<br\s*\/?>/gi, '\n')
    .replace(/<\/(p|li|h[1-6])>/gi, '\n')
    .replace(/&nbsp;/g, ' ')
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&amp;/g, '&');
  // Strip repeatedly until nothing changes so nested fragments ('<<script>...>') cannot
  // re-form a tag after one removal pass.
  let previous: string;
  do {
    previous = text;
    text = text.replace(/<[^>]*>/g, '');
  } while (text !== previous);
  text = text.replace(/\n{3,}/g, '\n\n').trim();
  return text ? text.slice(0, 4000) : undefined;
}

/**
 * Turns a raw electron-updater/Node error into a stable cause the Settings card can localize.
 * Order matters: our own development-run guard first, then network failures, then feed problems.
 */
export function classifyUpdateError(message: string): UpdateErrorCode {
  const m = message.toLowerCase();
  if (m.includes('installed app only') || m.includes('development run')) return 'dev-mode';
  if (
    m.includes('err_internet_disconnected') ||
    m.includes('err_network') ||
    m.includes('err_name_not_resolved') ||
    m.includes('enotfound') ||
    m.includes('eai_again') ||
    m.includes('etimedout') ||
    m.includes('econnrefused') ||
    m.includes('econnreset') ||
    m.includes('socket hang up') ||
    m.includes('connection reset') ||
    m.includes('connection refused') ||
    m.includes('timed out') ||
    m.includes('network') ||
    m.includes('offline')
  ) {
    return 'offline';
  }
  if (m.includes('latest.yml') || m.includes('404') || m.includes('403') || m.includes('http') || m.includes('feed')) return 'feed';
  return 'unknown';
}

/** True when `feed` is a newer release than `current` (dotted numbers; a final release beats its own -rc/-beta). */
export function isNewerVersion(feed: string, current: string): boolean {
  const parse = (v: string) => {
    const [core, pre] = v.trim().replace(/^v/i, '').split(/-(.+)/);
    return { nums: core.split('.').map((n) => parseInt(n, 10) || 0), pre: pre ?? '' };
  };
  const a = parse(feed);
  const b = parse(current);
  for (let i = 0; i < Math.max(a.nums.length, b.nums.length); i++) {
    const d = (a.nums[i] ?? 0) - (b.nums[i] ?? 0);
    if (d !== 0) return d > 0;
  }
  if (a.pre === b.pre) return false;
  if (!a.pre) return true; // final beats a pre-release of the same number
  if (!b.pre) return false;
  return a.pre > b.pre;
}

export class UpdateInstaller {
  private state: DesktopUpdateState;
  private busy = false;

  constructor(private readonly opts: UpdateInstallerOptions) {
    this.state = { state: 'idle', currentVersion: opts.currentVersion };
    const u = opts.updater;
    if (u) {
      // The app decides when to download and when to restart; a till must not restart by itself mid-sale.
      u.autoDownload = false;
      u.autoInstallOnAppQuit = false;
      u.allowPrerelease = /-/.test(opts.currentVersion);
      u.on('download-progress', (p) => {
        if (this.state.state === 'downloading') this.set({ ...this.state, percent: Math.max(0, Math.min(100, Math.round(p.percent))) });
      });
      u.on('error', (e) => {
        opts.log(`Updater error: ${e.message}`);
        // A background check that fails outside an explicit check() call still reaches the Settings card.
        // A download in flight and a downloaded update waiting for its restart keep their own states.
        if (this.state.state === 'idle' || this.state.state === 'none') this.fail(e.message);
      });
    }
  }

  getState(): DesktopUpdateState {
    return { ...this.state };
  }

  private set(next: DesktopUpdateState): void {
    this.state = next;
    this.opts.onState({ ...next });
  }

  private fail(message: string, code?: UpdateErrorCode): DesktopUpdateState {
    this.opts.log(`Update failed: ${message}`);
    this.set({
      state: 'error',
      currentVersion: this.opts.currentVersion,
      version: this.state.version,
      notes: this.state.notes,
      error: message,
      errorCode: code ?? classifyUpdateError(message),
    });
    return this.getState();
  }

  async check(): Promise<DesktopUpdateState> {
    if (this.busy) return this.getState();
    const u = this.opts.updater;
    if (!u || !this.opts.isPackaged) {
      return this.fail('Updates can be installed from the installed app only (this is a development run).');
    }
    this.busy = true;
    try {
      this.set({ state: 'checking', currentVersion: this.opts.currentVersion });
      u.setFeedURL({ provider: 'generic', url: this.opts.getFeedUrl(), channel: 'latest' });
      const result = await u.checkForUpdates();
      const version = result?.updateInfo.version;
      // An older or equal feed (a rolled-back or deleted release) is never offered as an update.
      if (!result || !version || result.isUpdateAvailable === false || !isNewerVersion(version, this.opts.currentVersion)) {
        this.set({ state: 'none', currentVersion: this.opts.currentVersion });
      } else {
        this.set({ state: 'available', currentVersion: this.opts.currentVersion, version, notes: releaseNotesToText(result.updateInfo.releaseNotes) });
      }
    } catch (err: unknown) {
      this.fail(err instanceof Error ? err.message : String(err));
    } finally {
      this.busy = false;
    }
    return this.getState();
  }

  async download(): Promise<DesktopUpdateState> {
    const u = this.opts.updater;
    if (this.busy || !u || this.state.state !== 'available') return this.getState();
    this.busy = true;
    try {
      this.set({ ...this.state, state: 'downloading', percent: 0 });
      await u.downloadUpdate();
      this.set({ state: 'downloaded', currentVersion: this.opts.currentVersion, version: this.state.version, notes: this.state.notes, percent: 100 });
    } catch (err: unknown) {
      // keep the version and notes so the user can try again from the "available" screen
      const message = err instanceof Error ? err.message : String(err);
      this.opts.log(`Update download failed: ${message}`);
      this.set({ state: 'error', currentVersion: this.opts.currentVersion, version: this.state.version, notes: this.state.notes, error: message, errorCode: classifyUpdateError(message) });
    } finally {
      this.busy = false;
    }
    return this.getState();
  }

  /** Quits the app and runs the installer, then starts the new version. Only after a finished download. */
  async install(): Promise<{ ok: boolean; error?: string }> {
    const u = this.opts.updater;
    if (!u || this.state.state !== 'downloaded') return { ok: false, error: 'No downloaded update to install' };
    try {
      await this.opts.beforeInstall?.();
    } catch (err: unknown) {
      this.opts.log(`Backup before update failed (continuing): ${err instanceof Error ? err.message : String(err)}`);
    }
    u.quitAndInstall(true, true);
    return { ok: true };
  }
}
