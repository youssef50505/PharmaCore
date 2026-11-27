const fs = require('node:fs');
const path = require('node:path');

const sidecarDir = path.join(__dirname, 'sidecar-dist', 'pharmacore-engine');
const sidecarBinary = path.join(
  sidecarDir,
  process.platform === 'win32' ? 'pharmacore-engine.exe' : 'pharmacore-engine'
);
const hasFrozenSidecar = fs.existsSync(sidecarBinary);

const extraResources = [
  {
    from: '../frontend/dist',
    to: 'frontend',
  },
];

if (hasFrozenSidecar) {
  extraResources.push({
    from: 'sidecar-dist/pharmacore-engine',
    to: 'engine',
  });
} else {
  extraResources.push({
    from: '../backend',
    to: 'backend',
    filter: [
      '**/*',
      '!.venv/**',
      '!**/__pycache__/**',
      '!data/*.db*',
      '!backups/*',
      '!tests/**',
    ],
  });
}

/** @type {import('electron-builder').Configuration} */
module.exports = {
  appId: 'com.pharmacore.desktop',
  productName: 'PharmaCore ERP',
  directories: {
    output: 'release',
  },
  files: [
    'dist/**/*',
    'assets/**/*',
    'package.json',
  ],
  extraResources,
  win: {
    icon: 'assets/icon.ico',
    target: [
      {
        target: 'nsis',
        arch: ['x64'],
      },
    ],
  },
  nsis: {
    oneClick: false,
    allowToChangeInstallationDirectory: true,
    createDesktopShortcut: true,
    createStartMenuShortcut: true,
    shortcutName: 'PharmaCore ERP',
    installerIcon: 'assets/icon.ico',
    uninstallerIcon: 'assets/icon.ico',
    include: 'build/installer.nsh',
  },
};
