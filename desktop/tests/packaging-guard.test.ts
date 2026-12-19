import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

const DESKTOP_ROOT = path.resolve(__dirname, '..');
const CONFIG = path.join(DESKTOP_ROOT, 'electron-builder.config.cjs');

/**
 * A build without the frozen engine used to package `../backend` (the Python source) and produce a normal-looking
 * installer. The installed app then needed a `python` on the customer's PC, which either is not there or is not ours,
 * and the counter went down with a screen telling the owner to run the same installer again. The freeze is the only
 * thing that makes a self-contained install, so the build refuses instead of shipping something that cannot start.
 */
function loadAsPackagingRun(): { status: number | null; output: string } {
  // electron-builder loads the config in its own process, so a packaging run is a process whose argv names it.
  const script = [
    `process.argv[1] = ${JSON.stringify(path.join(DESKTOP_ROOT, 'node_modules', 'electron-builder', 'out', 'cli', 'cli.js'))};`,
    `require(${JSON.stringify(CONFIG)});`,
  ].join('\n');
  const run = spawnSync(process.execPath, ['-e', script], { encoding: 'utf-8', cwd: DESKTOP_ROOT });
  return { status: run.status, output: `${run.stdout ?? ''}${run.stderr ?? ''}` };
}

function loadAsInspection(): { status: number | null; output: string } {
  const script = `const c = require(${JSON.stringify(CONFIG)}); process.stdout.write(JSON.stringify(c));`;
  const run = spawnSync(process.execPath, ['-e', script], { encoding: 'utf-8', cwd: DESKTOP_ROOT });
  return { status: run.status, output: `${run.stdout ?? ''}${run.stderr ?? ''}` };
}

describe('the installer build refuses to ship an install that cannot start', () => {
  const engine = path.join(DESKTOP_ROOT, 'sidecar-dist', 'pharmacore-engine');

  // The release workflow freezes the engine into sidecar-dist and only then runs this suite, so on a release runner
  // the engine is present and the premise of the first test cannot hold - the assertion below failed every release
  // build (Desktop Release on v2.0.9). Skip it there; the refusal itself stays checked on the PR runners, where the
  // engine has not been built yet.
  it.skipIf(fs.existsSync(engine))('fails the build when the freeze produced no engine', () => {
    const { status, output } = loadAsPackagingRun();
    expect(status, `the build config loaded without refusing:\n${output}`).not.toBe(0);
    expect(output).toMatch(/pharmacore-engine/);
    expect(output).toMatch(/build:sidecar|frozen engine/i);
  });

  it('still loads for a tool that only reads the paths it names', () => {
    // verify-packaging-manifest.mjs loads the same config on a runner where the engine has not been built yet, and
    // its job is to say which paths are produced by which build script. Refusing to load would turn that check into
    // a crash, so the refusal is tied to a packaging run and not to the file being read at all.
    const { status, output } = loadAsInspection();
    expect(status, output).toBe(0);
    const config = JSON.parse(output) as { extraResources?: Array<{ to?: string }> };
    expect(Array.isArray(config.extraResources)).toBe(true);
  });
});
