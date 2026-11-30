/**
 * Makes sure node_modules/electron has its binary.
 *
 * Since Electron 40 the npm package no longer downloads itself in a postinstall script (RFC #22), so a
 * `npm ci --ignore-scripts` leaves the package without its binary. Electron ships its own installer for
 * exactly this case (`install-electron`, node_modules/electron/install.js): it is a no-op when the binary
 * is there and downloads plus extracts it otherwise, resolving @electron/get from its own directory.
 *
 * Delegating to it keeps this script working across Electron versions, instead of reaching into
 * @electron/get ourselves and depending on how npm happened to lay the tree out.
 */
const { execFileSync } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const electronDir = path.resolve(__dirname, '..', 'node_modules', 'electron');
const pkg = require(path.join(electronDir, 'package.json'));

function platformPath() {
  switch (os.platform()) {
    case 'darwin':
      return 'Electron.app/Contents/MacOS/Electron';
    case 'win32':
      return 'electron.exe';
    default:
      return 'electron';
  }
}

const binaryPath = path.join(electronDir, 'dist', platformPath());
const pathTxt = path.join(electronDir, 'path.txt');

if (fs.existsSync(binaryPath) && fs.existsSync(pathTxt)) {
  process.exit(0);
}

console.log(`Electron ${pkg.version} binary missing, running its installer...`);
try {
  execFileSync(process.execPath, [path.join(electronDir, 'install.js')], { stdio: 'inherit' });
} catch (err) {
  console.error(`Electron ${pkg.version} installer failed: ${err instanceof Error ? err.message : String(err)}`);
  process.exit(1);
}

if (!fs.existsSync(binaryPath) || !fs.existsSync(pathTxt)) {
  console.error(`Electron ${pkg.version} is still missing its binary at ${binaryPath} after install`);
  process.exit(1);
}
console.log(`Electron ${pkg.version} ready at ${binaryPath}`);
