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

/**
 * Where installed apps look for latest.yml. Same value as DEFAULT_UPDATE_FEED_URL in src/updater/autoUpdater.ts
 * (tests/updater.test.ts fails if the two drift apart). Override for one build with PHARMACORE_UPDATE_FEED_URL.
 */
const updateFeedUrl =
  process.env.PHARMACORE_UPDATE_FEED_URL ||
  'https://github.com/youssef50505/PharmaCore/releases/latest/download';

/** @type {import('electron-builder').Configuration} */
module.exports = {
  appId: 'com.pharmacore.desktop',
  artifactName: 'PharmaCore-ERP-Setup-${version}.${ext}',
  // Publishing is done by .github/workflows/desktop-release.yml; this only makes electron-builder write latest.yml. channel 'latest' keeps the file name latest.yml for -rc versions too (default would be rc1.yml).
  publish: [{ provider: 'generic', url: updateFeedUrl, channel: 'latest' }],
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
