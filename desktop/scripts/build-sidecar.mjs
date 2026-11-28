#!/usr/bin/env node
/**
 * Builds the standalone PyInstaller FastAPI sidecar executable into
 * desktop/sidecar-dist/pharmacore-engine/ using backend/pharmacore_engine.spec.
 */
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const DESKTOP_ROOT = path.resolve(__dirname, '..');
const REPO_ROOT = path.resolve(DESKTOP_ROOT, '..');
const BACKEND_ROOT = path.join(REPO_ROOT, 'backend');
const SPEC_FILE = path.join(BACKEND_ROOT, 'pharmacore_engine.spec');
const DIST_PATH = path.join(DESKTOP_ROOT, 'sidecar-dist');
const WORK_PATH = path.join(DESKTOP_ROOT, 'sidecar-build');

function resolvePython() {
  const candidates = [
    process.env.PHARMACORE_PYTHON || '',
    path.join(BACKEND_ROOT, '.venv', 'Scripts', 'python.exe'),
    path.join(BACKEND_ROOT, '.venv', 'bin', 'python'),
    process.platform === 'win32' ? 'python' : 'python3',
  ].filter(Boolean);

  for (const c of candidates) {
    if (c.includes(path.sep)) {
      if (fs.existsSync(c)) return c;
    } else {
      return c;
    }
  }
  return process.platform === 'win32' ? 'python' : 'python3';
}

function main() {
  if (!fs.existsSync(SPEC_FILE)) {
    console.error(`[build:sidecar] Missing PyInstaller spec file: ${SPEC_FILE}`);
    console.error('Make sure backend/pharmacore_engine.spec exists before building the frozen engine.');
    process.exit(1);
  }

  const py = resolvePython();
  const check = spawnSync(py, ['-c', 'import PyInstaller; print(PyInstaller.__version__)'], {
    cwd: BACKEND_ROOT,
    encoding: 'utf-8',
  });

  if (check.status !== 0) {
    const pipHint =
      process.platform === 'win32'
        ? `${path.join(BACKEND_ROOT, '.venv', 'Scripts', 'pip.exe')} install pyinstaller`
        : `${path.join(BACKEND_ROOT, '.venv', 'bin', 'pip')} install pyinstaller`;
    console.error(`[build:sidecar] PyInstaller is not installed for Python interpreter: ${py}`);
    console.error(`Install it first with:\n  ${pipHint}`);
    process.exit(1);
  }

  console.log(`[build:sidecar] Using Python: ${py} (PyInstaller ${check.stdout.trim()})`);
  console.log(`[build:sidecar] Building ${SPEC_FILE} -> ${DIST_PATH}`);

  fs.mkdirSync(DIST_PATH, { recursive: true });
  fs.mkdirSync(WORK_PATH, { recursive: true });

  const result = spawnSync(
    py,
    [
      '-m',
      'PyInstaller',
      SPEC_FILE,
      '--distpath',
      DIST_PATH,
      '--workpath',
      WORK_PATH,
      '--noconfirm',
      '--clean',
    ],
    {
      cwd: BACKEND_ROOT,
      stdio: 'inherit',
    }
  );

  if (result.status !== 0) {
    console.error(`[build:sidecar] PyInstaller build failed with exit code ${result.status ?? 1}`);
    process.exit(result.status ?? 1);
  }

  const exeName = process.platform === 'win32' ? 'pharmacore-engine.exe' : 'pharmacore-engine';
  const expectedExe = path.join(DIST_PATH, 'pharmacore-engine', exeName);
  if (!fs.existsSync(expectedExe)) {
    console.error(`[build:sidecar] Build completed but expected executable not found at: ${expectedExe}`);
    process.exit(1);
  }

  console.log(`[build:sidecar] Ready: ${expectedExe}`);
}

main();
