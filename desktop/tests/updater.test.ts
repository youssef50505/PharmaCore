import { createRequire } from 'node:module';
import { describe, expect, it } from 'vitest';
import {
  compareSemver,
  DEFAULT_UPDATE_FEED_URL,
  DesktopUpdater,
  parseLatestYml,
  safeReleaseUrl,
} from '../src/updater/autoUpdater';

const require = createRequire(import.meta.url);

const LATEST_YML = `version: 2.0.0
files:
  - url: PharmaCore-ERP-Setup-2.0.0.exe
    sha512: abc123==
    size: 123456
path: PharmaCore-ERP-Setup-2.0.0.exe
sha512: abc123==
releaseDate: '2026-12-01T10:00:00.000Z'
`;

describe('compareSemver with pre-releases', () => {
  it('ranks a final release above its release candidates', () => {
    expect(compareSemver('2.0.0', '2.0.0-rc1')).toBe(1);
    expect(compareSemver('2.0.0-rc1', '2.0.0')).toBe(-1);
  });

  it('orders release candidates numerically, not as text', () => {
    expect(compareSemver('2.0.0-rc2', '2.0.0-rc1')).toBe(1);
    expect(compareSemver('2.0.0-rc10', '2.0.0-rc2')).toBe(1);
    expect(compareSemver('2.0.0-rc.10', '2.0.0-rc.2')).toBe(1);
    expect(compareSemver('2.0.0-rc1', 'v2.0.0-rc1')).toBe(0);
  });

  it('keeps plain version ordering and ignores build metadata', () => {
    expect(compareSemver('2.1.0', '2.0.9')).toBe(1);
    expect(compareSemver('2.0.0+build5', '2.0.0')).toBe(0);
    expect(compareSemver('2.0.0-rc1', '1.9.9')).toBe(1);
  });
});

describe('parseLatestYml', () => {
  it('reads version, installer path and release date', () => {
    expect(parseLatestYml(LATEST_YML)).toEqual({
      version: '2.0.0',
      path: 'PharmaCore-ERP-Setup-2.0.0.exe',
      releaseDate: '2026-12-01T10:00:00.000Z',
    });
  });

  it('returns null when there is no version', () => {
    expect(parseLatestYml('files: []\n')).toBeNull();
  });
});

describe('DesktopUpdater with a latest.yml feed', () => {
  it('requests latest.yml under the feed folder and reports a newer version with the installer link', async () => {
    const urls: string[] = [];
    const updater = new DesktopUpdater({
      fetchTextFn: async (url) => {
        urls.push(url);
        return LATEST_YML;
      },
    });
    const info = await updater.checkForUpdates('2.0.0-rc1', 'https://example.test/releases/latest/download/');
    expect(urls).toEqual(['https://example.test/releases/latest/download/latest.yml']);
    expect(info.checked).toBe(true);
    expect(info.updateAvailable).toBe(true);
    expect(info.latestVersion).toBe('2.0.0');
    expect(info.releaseUrl).toBe('https://example.test/releases/latest/download/PharmaCore-ERP-Setup-2.0.0.exe');
  });

  it('says no update when already on the latest version', async () => {
    const updater = new DesktopUpdater({ fetchTextFn: async () => LATEST_YML });
    const info = await updater.checkForUpdates('2.0.0', 'https://example.test/feed');
    expect(info.checked).toBe(true);
    expect(info.updateAvailable).toBe(false);
  });

  it('reports an error instead of throwing when the feed is unreachable', async () => {
    const updater = new DesktopUpdater({
      fetchTextFn: async () => {
        throw new Error('Update feed returned HTTP 404');
      },
    });
    const info = await updater.checkForUpdates('2.0.0', 'https://example.test/feed');
    expect(info.checked).toBe(false);
    expect(info.updateAvailable).toBe(false);
    expect(info.error).toContain('404');
  });

  it('reports an error when latest.yml has no version', async () => {
    const updater = new DesktopUpdater({ fetchTextFn: async () => 'files: []\n' });
    const info = await updater.checkForUpdates('2.0.0', 'https://example.test/feed');
    expect(info.checked).toBe(false);
    expect(info.error).toContain('version');
  });

  it('uses the default feed only when none is configured, and stays offline when there is no default', async () => {
    const urls: string[] = [];
    const withDefault = new DesktopUpdater({
      defaultFeedUrl: DEFAULT_UPDATE_FEED_URL,
      fetchTextFn: async (url) => {
        urls.push(url);
        return LATEST_YML;
      },
    });
    await withDefault.checkForUpdates('2.0.0', '');
    expect(urls[0]).toBe(`${DEFAULT_UPDATE_FEED_URL}/latest.yml`);

    const offline = await new DesktopUpdater({ fetchTextFn: async () => LATEST_YML }).checkForUpdates('2.0.0', '');
    expect(offline.checked).toBe(true);
    expect(offline.updateAvailable).toBe(false);
  });
});

describe('release configuration', () => {
  it('publishes to the same feed the app reads, with a stable installer name', () => {
    const config = require('../electron-builder.config.cjs');
    expect(config.publish).toEqual([{ provider: 'generic', url: DEFAULT_UPDATE_FEED_URL, channel: 'latest' }]);
    expect(config.artifactName).toBe('PharmaCore-ERP-Setup-${version}.${ext}');
  });

  it('keeps package.json version valid for the release tag check', () => {
    const pkg = require('../package.json');
    expect(pkg.version).toMatch(/^\d+\.\d+\.\d+(-[0-9A-Za-z.]+)?$/);
    expect(pkg.build).toBeUndefined();
  });
});

describe('safeReleaseUrl', () => {
  it('keeps plain web addresses', () => {
    expect(safeReleaseUrl('https://github.com/youssef50505/PharmaCore/releases/tag/v2.0.0')).toBe(
      'https://github.com/youssef50505/PharmaCore/releases/tag/v2.0.0',
    );
  });

  it('drops anything the operating system could launch or that embeds credentials', () => {
    for (const bad of ['file:///C:/Windows/System32/calc.exe', 'smb://host/share', 'ms-msdt:/id', 'javascript:alert(1)', 'https://u:p@example.com/', 'not a url', '']) {
      expect(safeReleaseUrl(bad)).toBeUndefined();
    }
    expect(safeReleaseUrl(undefined)).toBeUndefined();
  });
});
