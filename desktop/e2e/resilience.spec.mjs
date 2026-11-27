/**
 * PharmaCore ERP: Electron desktop resilience e2e.
 *
 * Real Electron + real FastAPI engine, isolated user data. Covers what the screen walk in
 * desktop-app.spec.mjs does not:
 *   1. The engine is killed from outside: the watchdog restarts it and the app keeps working.
 *   2. A second launch with the same user data does not start a second app or engine.
 *   3. Quitting stops the engine: no orphan holds the database or the port.
 *
 * Env (optional): PHARMACORE_PYTHON, PHARMACORE_E2E_NO_SANDBOX=1 (CI runners without a usable
 * chrome-sandbox), PHARMACORE_E2E_KEEP_TMP=1.
 * Run: cd desktop && npm run build && xvfb-run -a node e2e/resilience.spec.mjs
 */
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const require = createRequire(import.meta.url);
const DESKTOP_DIR = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const REPO_ROOT = path.resolve(DESKTOP_DIR, '..');
const NO_SANDBOX = process.env.PHARMACORE_E2E_NO_SANDBOX === '1';

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function loadElectronDriver() {
  for (const load of [
    () => require('playwright-core'),
    () => require(path.join(REPO_ROOT, 'frontend', 'node_modules', 'playwright-core')),
  ]) {
    try {
      const mod = load();
      if (mod && mod._electron) return mod._electron;
    } catch {
      // try next
    }
  }
  throw new Error('playwright-core not found. Run npm ci in desktop/ or frontend/.');
}

function electronBinary() {
  const bin = require(path.join(DESKTOP_DIR, 'node_modules', 'electron'));
  if (typeof bin !== 'string' || !fs.existsSync(bin)) {
    throw new Error('Electron binary missing. Run "cd desktop && npm run ensure:electron".');
  }
  return bin;
}

function freePort() {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.listen(0, '127.0.0.1', () => {
      const { port } = srv.address();
      srv.close(() => resolve(port));
    });
    srv.on('error', reject);
  });
}

function alive(pid) {
  try {
    process.kill(pid, 0);
    return true;
  } catch {
    return false;
  }
}

async function until(label, timeoutMs, probe) {
  const deadline = Date.now() + timeoutMs;
  let last;
  while (Date.now() < deadline) {
    last = await probe();
    if (last) return last;
    await sleep(250);
  }
  throw new Error(`Timed out waiting for: ${label}`);
}

async function main() {
  for (const f of [path.join(DESKTOP_DIR, 'dist', 'main.js'), path.join(REPO_ROOT, 'frontend', 'dist', 'index.html')]) {
    if (!fs.existsSync(f)) throw new Error(`Missing ${f}. Build desktop and frontend first.`);
  }
  const port = await freePort();
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'pharmacore-resilience-'));
  const userData = path.join(tmp, 'userdata');
  fs.mkdirSync(path.join(userData, 'data'), { recursive: true });
  fs.writeFileSync(path.join(userData, 'desktop-config.json'), JSON.stringify({ mode: 'local', localPort: port }));

  const env = { ...process.env, PHARMACORE_DEMO_DATA: '1', PHARMACORE_DATA_DIR: path.join(userData, 'data'), APPDATA: path.join(tmp, 'a'), LOCALAPPDATA: path.join(tmp, 'l') };
  delete env.ELECTRON_RUN_AS_NODE;
  const args = [DESKTOP_DIR, `--user-data-dir=${userData}`, ...(NO_SANDBOX ? ['--no-sandbox'] : [])];

  let app = null;
  let enginePid = null;
  let ok = false;
  try {
    app = await loadElectronDriver().launch({ executablePath: electronBinary(), args, cwd: DESKTOP_DIR, env, timeout: 45000 });
    const page = await app.firstWindow({ timeout: 30000 });
    const status = () => page.evaluate(() => window.pharmacoreDesktop.getStatus()).catch(() => null);

    console.log('1. engine killed from outside: watchdog restarts it');
    await page.waitForURL(/^http:\/\/127\.0\.0\.1:\d+\//, { timeout: 60000 });
    const first = await until('engine running', 30000, async () => {
      const s = await status();
      return s && s.state === 'running' && s.pid ? s : null;
    });
    enginePid = first.pid;
    process.kill(enginePid, 'SIGKILL');
    const second = await until('engine restarted with a new pid', 40000, async () => {
      const s = await status();
      return s && s.state === 'running' && s.pid && s.pid !== enginePid ? s : null;
    });
    assert.ok(second.restarts >= 1, 'restart counter should show the crash');
    const health = await page.evaluate(async () => (await fetch('/api/health')).status);
    assert.equal(health, 200, 'API unreachable through the app after the restart');
    enginePid = second.pid;
    console.log(`   engine ${first.pid} killed, new engine ${second.pid} serving`);

    console.log('2. second launch with the same user data hands over to the first app');
    const secondApp = spawn(electronBinary(), args, { cwd: DESKTOP_DIR, env, stdio: 'ignore' });
    const exitCode = await new Promise((resolve) => {
      const t = setTimeout(() => {
        secondApp.kill('SIGKILL');
        resolve('timeout');
      }, 20000);
      secondApp.once('exit', (code) => {
        clearTimeout(t);
        resolve(code);
      });
    });
    assert.notEqual(exitCode, 'timeout', 'second instance did not exit');
    assert.equal(app.windows().length, 1, 'a second window opened');
    const still = await status();
    assert.equal(still.pid, enginePid, 'a second instance replaced the running engine');
    console.log('   second instance exited, one window, same engine');

    console.log('3. quitting stops the engine');
    await app.close().catch(() => undefined);
    app = null;
    await until('engine process gone', 15000, async () => !alive(enginePid));
    await until('port released', 10000, async () => {
      try {
        await fetch(`http://127.0.0.1:${port}/api/health`, { signal: AbortSignal.timeout(800) });
        return false;
      } catch {
        return true;
      }
    });
    console.log('   engine process ended, port free');
    ok = true;
    console.log('Resilience e2e passed.');
  } finally {
    if (app) await app.close().catch(() => undefined);
    if (enginePid && alive(enginePid)) process.kill(enginePid, 'SIGKILL');
    if (ok || process.env.PHARMACORE_E2E_KEEP_TMP !== '1') fs.rmSync(tmp, { recursive: true, force: true });
  }
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
