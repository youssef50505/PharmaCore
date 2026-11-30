// The release workflow re-signs the installer AFTER electron-builder wrote latest.yml and the
// .blockmap, so scripts/refresh-latest-yml.mjs rewrites the feed for the signed bytes. If the
// feed and the installer ever disagree, every installed app rejects the update.
import { createHash } from 'node:crypto';
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { afterEach, describe, expect, it } from 'vitest';

const tempDirs: string[] = [];

function makeTempDir(prefix: string): string {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), prefix));
  tempDirs.push(dir);
  return dir;
}

afterEach(() => {
  while (tempDirs.length > 0) {
    fs.rmSync(tempDirs.pop()!, { recursive: true, force: true });
  }
});

const script = path.resolve(__dirname, '..', 'scripts', 'refresh-latest-yml.mjs');
const pkgVersion = JSON.parse(fs.readFileSync(path.resolve(__dirname, '..', 'package.json'), 'utf8')).version;

function runRefresh(exePath: string): string {
  execFileSync(process.execPath, [script, exePath], { stdio: 'pipe' });
  return fs.readFileSync(path.join(path.dirname(exePath), 'latest.yml'), 'utf8');
}

describe('refresh-latest-yml', () => {
  it('writes a feed whose sha512 and sizes match the (re-signed) exe and its blockmap', () => {
    const dir = makeTempDir('latest-yml-');
    const exe = path.join(dir, `PharmaCore-ERP-Setup-${pkgVersion}.exe`);
    const content = Buffer.from('pretend this is a signed installer');
    fs.writeFileSync(exe, content);
    fs.writeFileSync(`${exe}.blockmap`, Buffer.from('blockmap-bytes'));

    const yml = runRefresh(exe);
    const sha512 = createHash('sha512').update(content).digest('base64');

    expect(yml).toContain(`version: ${pkgVersion}`);
    expect(yml).toContain(`url: PharmaCore-ERP-Setup-${pkgVersion}.exe`);
    expect(yml).toContain(`sha512: ${sha512}`);
    expect(yml).toContain(`size: ${content.length}`);
    expect(yml).toContain('blockMapSize: 14');
    expect(yml).toMatch(/releaseDate: '\d{4}-\d{2}-\d{2}T/);
  });

  it('fails loudly when the blockmap was not regenerated first', () => {
    const dir = makeTempDir('latest-yml-missing-');
    const exe = path.join(dir, 'setup.exe');
    fs.writeFileSync(exe, 'x');
    expect(() => runRefresh(exe)).toThrow();
    expect(fs.existsSync(path.join(dir, 'latest.yml'))).toBe(false);
  });
});
