/**
 * PharmaCore Desktop: safe-upgrade drill on a copy of realistic data.
 *
 * Drives the compiled SidecarManager (desktop/dist) against the real FastAPI backend:
 *   1. Fresh start with demo data builds a realistic database at the newest revision.
 *   2. The database is downgraded to an old revision, as an install from an older release would be.
 *   3. Starting the desktop must back up first, upgrade to head, keep every row, and serve /api/health.
 *   4. Downgrade again, make the backup folder unwritable: the desktop must refuse to start the engine
 *      and the database file must stay byte for byte the same.
 *
 * Env: PHARMACORE_PYTHON (python with backend requirements; default python3).
 * Run: cd desktop && npm run build && node e2e/upgrade-drill.mjs
 */
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import crypto from 'node:crypto';
import fs from 'node:fs';
import http from 'node:http';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const require = createRequire(import.meta.url);
const HERE = path.dirname(fileURLToPath(import.meta.url));
const DESKTOP = path.resolve(HERE, '..');
const BACKEND = path.resolve(DESKTOP, '..', 'backend');
const PYTHON = process.env.PHARMACORE_PYTHON || 'python3';
const OLD_REVISION = '0006_register_missing_fks';

const { SidecarManager, UpgradeBlockedError } = require(path.join(DESKTOP, 'dist', 'sidecar', 'manager.js'));
const { RotatingFileLogger, resolveLogFilePath } = require(path.join(DESKTOP, 'dist', 'logging', 'logger.js'));
const { DEFAULT_CONFIG } = require(path.join(DESKTOP, 'dist', 'config', 'store.js'));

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

function getJson(url) {
  return new Promise((resolve, reject) => {
    http.get(url, (res) => {
      let body = '';
      res.on('data', (c) => (body += c));
      res.on('end', () => resolve({ status: res.statusCode, body }));
    }).on('error', reject);
  });
}

const sha256 = (file) => crypto.createHash('sha256').update(fs.readFileSync(file)).digest('hex');

function sqliteSnapshot(dbFile) {
  const script = [
    'import sqlite3, json, sys',
    'c = sqlite3.connect(sys.argv[1])',
    "tables = [r[0] for r in c.execute(\"select name from sqlite_master where type='table' and name not like 'sqlite_%'\")]",
    "counts = {t: c.execute('select count(*) from \"%s\"' % t).fetchone()[0] for t in tables if t != 'alembic_version'}",
    "rev = c.execute('select version_num from alembic_version').fetchone()",
    'print(json.dumps({"revision": rev[0] if rev else None, "counts": counts}))',
  ].join('\n');
  return JSON.parse(execFileSync(PYTHON, ['-c', script, dbFile], { encoding: 'utf-8' }));
}

// 0085_line_tax_treatment refuses to drop the VAT treatment columns while any row still carries a treatment that
// is not the shop rate: dropping them would lose the reason those lines were not taxed. This drill goes below 0085
// on purpose, on a throwaway copy, so the copy is un-classified first. Nothing the drill proves moves - the columns
// and the reason codes are dropped by that downgrade anyway, and the row counts it compares are untouched. The
// catalogue keeps its exemptions everywhere that matters; only this copy, on its way to an old revision, forgets them.
function releaseClassifiedRows(dbFile) {
  // One python program, not a list of lines: a SQL string split across array elements is an unterminated literal.
  const script = `
import sqlite3, sys
c = sqlite3.connect(sys.argv[1])
def cols(t):
    return {r[1] for r in c.execute("pragma table_info(%s)" % t)}
released = 0
if 'tax_treatment' in cols('medicines'):
    released += c.execute("UPDATE medicines SET tax_treatment = 'shop', tax_reason_code = 'shop_default', tax_note = '' WHERE tax_treatment <> 'shop'").rowcount
if 'tax_treatment' in cols('sale_items'):
    released += c.execute("UPDATE sale_items SET tax_treatment = 'shop', tax_reason_code = 'shop_default', tax_note = '' WHERE tax_treatment IS NOT NULL AND tax_treatment <> 'shop'").rowcount
c.commit()
print(released)
`;
  return Number(execFileSync(PYTHON, ['-c', script, dbFile], { encoding: 'utf-8' }).trim());
}

function alembicDowngrade(env, revision, dbFile) {
  const released = releaseClassifiedRows(dbFile);
  if (released) console.log(`   un-classified ${released} row(s) so 0085 can drop its columns`);
  execFileSync(PYTHON, ['-m', 'alembic', '-c', 'alembic.ini', 'downgrade', revision], {
    cwd: BACKEND,
    env,
    stdio: 'pipe',
  });
}

async function main() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'pharmacore-drill-'));
  const dirs = {
    userData: root,
    dataDir: path.join(root, 'data'),
    backupDir: path.join(root, 'backups'),
    logDir: path.join(root, 'logs'),
  };
  for (const d of [dirs.dataDir, dirs.backupDir, dirs.logDir]) fs.mkdirSync(d, { recursive: true });
  const dbFile = path.join(dirs.dataDir, 'pharmacore.db');
  const port = await freePort();
  const cfg = { ...DEFAULT_CONFIG, localPort: port };
  const secretKey = 'd'.repeat(48);
  const envSource = { ...process.env, PHARMACORE_DEMO_DATA: '1', PHARMACORE_PYTHON: PYTHON };

  const makeManager = () =>
    new SidecarManager({
      isPackaged: false,
      resourcesPath: root,
      repoRoot: path.resolve(DESKTOP, '..'),
      appVersion: '0.0.0-drill',
      dirs,
      secretKey,
      logger: new RotatingFileLogger({ filePath: resolveLogFilePath(dirs.logDir, 'desktop') }),
      backendLogger: new RotatingFileLogger({ filePath: resolveLogFilePath(dirs.logDir, 'backend') }),
      envSource,
      watchdogIntervalMs: 0,
      healthPollAttempts: 120,
    });

  const backendEnv = {
    ...process.env,
    PHARMACORE_DATA_DIR: dirs.dataDir,
    PHARMACORE_BACKUP_DIR: dirs.backupDir,
    PHARMACORE_SECRET_KEY: secretKey,
    DATABASE_URL: `sqlite:///${dbFile.replace(/\\/g, '/')}`,
  };

  let mgr = makeManager();
  let ok = false;
  try {
    console.log('1. fresh start builds a realistic demo database');
    await mgr.start(cfg);
    assert.equal(mgr.getStatus().state, 'running');
    await mgr.stop();
    // The app creates its tables on first start without tracking a revision. Bring the copy to head the way
    // an installed release would be, then forget the backup that step wrote.
    execFileSync(PYTHON, ['-m', 'app.modules.platform.safe_upgrade'], { cwd: BACKEND, env: backendEnv, stdio: 'pipe' });
    for (const f of fs.readdirSync(dirs.backupDir)) fs.rmSync(path.join(dirs.backupDir, f), { force: true });
    const headSnapshot = sqliteSnapshot(dbFile);
    assert.ok(headSnapshot.revision, 'database was not stamped');
    assert.ok(headSnapshot.counts.sales > 0 && headSnapshot.counts.users > 0, 'demo data was not seeded');
    console.log(`   revision ${headSnapshot.revision}, ${Object.keys(headSnapshot.counts).length} tables, sales=${headSnapshot.counts.sales}`);

    console.log(`2. downgrade the copy to ${OLD_REVISION} (an install from an older release)`);
    alembicDowngrade(backendEnv, OLD_REVISION, dbFile);
    const before = sqliteSnapshot(dbFile);
    assert.equal(before.revision, OLD_REVISION);
    assert.equal(fs.readdirSync(dirs.backupDir).length, 0, 'backup folder should be empty before the upgrade');

    console.log('3. desktop start: backup first, upgrade, keep every row, serve health');
    mgr = makeManager();
    await mgr.start(cfg);
    assert.equal(mgr.getStatus().state, 'running');
    const health = await getJson(`http://127.0.0.1:${port}/api/health`);
    assert.equal(health.status, 200);
    await mgr.stop();
    const backups = fs.readdirSync(dirs.backupDir);
    assert.ok(backups.length >= 1, 'no pre-upgrade backup was written');
    const after = sqliteSnapshot(dbFile);
    assert.equal(after.revision, headSnapshot.revision, 'database did not reach the newest revision');
    for (const [table, count] of Object.entries(before.counts)) {
      assert.equal(after.counts[table], count, `row count changed in ${table}`);
    }
    console.log(`   backup(s): ${backups.join(', ')}; row counts preserved in ${Object.keys(before.counts).length} tables`);

    console.log('4. backup cannot be written: the engine must not start and the database must not change');
    alembicDowngrade(backendEnv, OLD_REVISION, dbFile);
    const hashBefore = sha256(dbFile);
    const backupsBefore = fs.readdirSync(dirs.backupDir).length;
    fs.chmodSync(dirs.backupDir, 0o555);
    try {
      mgr = makeManager();
      await assert.rejects(() => mgr.start(cfg), (err) => err instanceof UpgradeBlockedError);
    } finally {
      fs.chmodSync(dirs.backupDir, 0o755);
    }
    assert.equal(mgr.getStatus().state, 'error');
    assert.match(mgr.getStatus().lastError, /not started/);
    assert.equal(fs.readdirSync(dirs.backupDir).length, backupsBefore, 'a backup appeared although the folder was read-only');
    assert.equal(sha256(dbFile), hashBefore, 'database changed although the backup failed');
    await assert.rejects(() => getJson(`http://127.0.0.1:${port}/api/health`), 'an engine is serving despite the blocked upgrade');
    await mgr.stop();
    console.log('   engine refused to start, database untouched');
    ok = true;
    console.log('Upgrade drill passed.');
  } finally {
    await mgr.stop().catch(() => undefined);
    if (!ok) {
      // Show why the engine failed in the CI log: the temp folder is deleted right after.
      try {
        for (const f of fs.readdirSync(dirs.logDir)) {
          const txt = fs.readFileSync(path.join(dirs.logDir, f), 'utf8');
          console.error(`----- ${f} (last 60 lines) -----\n${txt.split('\n').slice(-60).join('\n')}`);
        }
      } catch {
        // ignore
      }
    }
    try {
      fs.chmodSync(dirs.backupDir, 0o755);
    } catch {
      // ignore
    }
    if (process.env.PHARMACORE_E2E_KEEP_TMP !== '1') fs.rmSync(root, { recursive: true, force: true });
    else console.log(`Kept ${root} for debugging`);
  }
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
