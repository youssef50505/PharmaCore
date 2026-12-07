#!/usr/bin/env node
/** Refreshes the Content-Security-Policy <meta> of each local page after its inline script changed. */
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import { execFileSync } from 'node:child_process';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const out = path.join(root, '.csp-build');
execFileSync(process.execPath, [path.join(root, 'node_modules', 'typescript', 'bin', 'tsc'), 'src/security/csp.ts', '--outDir', out, '--module', 'commonjs', '--target', 'es2022', '--ignoreConfig', '--skipLibCheck', '--esModuleInterop', '--types', 'node'], { cwd: root, stdio: 'inherit' });
const { withFreshCsp } = createRequire(import.meta.url)(path.join(out, 'csp.js'));
for (const page of ['splash.html', 'setup-wizard.html', 'engine-error.html', 'version-mismatch.html']) {
  const file = path.join(root, 'assets', page);
  const before = fs.readFileSync(file, 'utf8');
  const after = withFreshCsp(before);
  if (after !== before) { fs.writeFileSync(file, after); console.log(`updated ${page}`); }
}
fs.rmSync(out, { recursive: true, force: true });
