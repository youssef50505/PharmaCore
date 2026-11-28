const { execFileSync } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const electronDir = path.resolve(__dirname, '..', 'node_modules', 'electron');
const distDir = path.join(electronDir, 'dist');
const pathTxt = path.join(electronDir, 'path.txt');
const pkg = require(path.join(electronDir, 'package.json'));

function getPlatformPath() {
  switch (os.platform()) {
    case 'darwin':
      return 'Electron.app/Contents/MacOS/Electron';
    case 'win32':
      return 'electron.exe';
    default:
      return 'electron';
  }
}

const platformPath = getPlatformPath();
const binaryPath = path.join(distDir, platformPath);

if (fs.existsSync(binaryPath) && fs.existsSync(pathTxt)) {
  process.exit(0);
}

async function main() {
  const { downloadArtifact } = require(path.resolve(__dirname, '..', 'node_modules', '@electron', 'get'));
  const zipPath = await downloadArtifact({
    version: pkg.version,
    artifactName: 'electron',
    checksums: require(path.join(electronDir, 'checksums.json')),
    platform: os.platform(),
    arch: process.arch,
  });

  fs.mkdirSync(distDir, { recursive: true });
  // Windows 10/11 includes bsdtar (`tar`) which extracts large archives reliably without zip-stream quirks
  try {
    execFileSync('tar', ['-xf', zipPath, '-C', distDir], { stdio: 'inherit' });
  } catch {
    const extract = require(path.resolve(__dirname, '..', 'node_modules', 'extract-zip'));
    await extract(zipPath, { dir: distDir });
  }

  const srcDts = path.join(distDir, 'electron.d.ts');
  const dstDts = path.join(electronDir, 'electron.d.ts');
  if (fs.existsSync(srcDts)) {
    fs.renameSync(srcDts, dstDts);
  }
  fs.writeFileSync(pathTxt, platformPath, 'utf-8');

  if (!fs.existsSync(binaryPath)) {
    throw new Error(`Electron binary missing after extraction at ${binaryPath}`);
  }
  console.log(`Electron v${pkg.version} ready at ${binaryPath}`);
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
