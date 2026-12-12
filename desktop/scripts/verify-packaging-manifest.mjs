#!/usr/bin/env node
/**
 * Every path the Windows installer build reads must exist before electron-builder runs.
 *
 * electron-builder only touches these paths at release time (desktop-release.yml, on a tag, on a Windows
 * runner), so a renamed asset, a moved installer include or a dropped `extraResources` source is merged
 * green and found when somebody tags a release. This check runs in the desktop job on every pull request
 * instead: a source path named by electron-builder.config.cjs must exist in the tree, and a build output it
 * names must have a script that produces it.
 *
 * What it cannot catch, and nobody should read it as covering: whether electron-builder itself succeeds,
 * whether the NSIS installer installs, whether the packaged app starts, and whether a file that exists is
 * the right file. Those need a Windows runner and the real build (desktop-release.yml does them).
 */
import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const DESKTOP = path.resolve(import.meta.dirname, '..');
const ROOT = path.resolve(DESKTOP, '..');
const problems = [];
const checked = [];

function scriptsOf(pkgDir) {
  const file = path.join(pkgDir, 'package.json');
  if (!fs.existsSync(file)) return {};
  return JSON.parse(fs.readFileSync(file, 'utf8')).scripts || {};
}

/** A path the config names: either it exists, or it is build output with a script that produces it. */
function expectPath(relFromDesktop, { producedBy = null, what } = {}) {
  const abs = path.resolve(DESKTOP, relFromDesktop);
  const shown = path.relative(ROOT, abs) || '.';
  if (fs.existsSync(abs)) {
    checked.push(`present  ${shown}${what ? '  (' + what + ')' : ''}`);
    return;
  }
  if (producedBy) {
    const { pkgDir, script } = producedBy;
    const scripts = scriptsOf(pkgDir);
    if (scripts[script]) {
      checked.push(`build    ${shown}  (produced by ${path.relative(ROOT, pkgDir) || '.'} npm run ${script})`);
      return;
    }
    problems.push(`${shown} is missing and ${path.relative(ROOT, pkgDir) || '.'} has no "${script}" script to build it`);
    return;
  }
  problems.push(`${shown} is missing${what ? ' (' + what + ')' : ''}`);
}

const cfg = require(path.join(DESKTOP, 'electron-builder.config.cjs'));

// files[]: each entry is a path or a glob; check the root segment of each
for (const entry of cfg.files || []) {
  const root = entry.split('/')[0];
  if (root === 'dist') {
    expectPath('dist', { what: 'compiled main/preload', producedBy: { pkgDir: DESKTOP, script: 'build' } });
  } else if (root === 'assets') {
    expectPath('assets', { what: 'icons, splash, wizard pages' });
  } else {
    expectPath(root, { what: 'packaged file' });
  }
}

// extraResources[]: the frontend bundle and either the frozen sidecar or the backend source tree
for (const res of cfg.extraResources || []) {
  const from = res.from;
  if (from === '../frontend/dist') {
    expectPath(from, { what: 'built till UI', producedBy: { pkgDir: path.join(ROOT, 'frontend'), script: 'build' } });
  } else if (from === 'sidecar-dist/pharmacore-engine') {
    expectPath(from, { what: 'frozen Python engine', producedBy: { pkgDir: DESKTOP, script: 'build:sidecar' } });
  } else {
    expectPath(from, { what: 'extra resource' });
  }
}

// the icons and the NSIS include are plain files: no build produces them, so a rename must fail here
expectPath(cfg.win?.icon || 'assets/icon.ico', { what: 'window/installer icon' });
for (const [key, value] of Object.entries(cfg.nsis || {})) {
  if (typeof value === 'string' && (key.endsWith('Icon') || key === 'include')) {
    expectPath(value, { what: `nsis.${key}` });
  }
}

for (const line of checked) console.log(line);
if (problems.length) {
  console.error('\nPackaging manifest problems (electron-builder would fail at release time):');
  for (const p of problems) console.error('  - ' + p);
  process.exit(1);
}
console.log(`ok: every path electron-builder.config.cjs names is present or has a build script (${checked.length} checked)`);
