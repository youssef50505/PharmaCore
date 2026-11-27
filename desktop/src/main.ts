import { app, BrowserWindow, ipcMain, Menu, nativeImage, shell, Tray } from 'electron';
import { ChildProcess, spawn } from 'node:child_process';
import crypto from 'node:crypto';
import fs from 'node:fs';
import http from 'node:http';
import https from 'node:https';
import path from 'node:path';
import { URL } from 'node:url';

export interface DesktopConfig {
  mode: 'local' | 'lan';
  lanServerUrl: string;
  localPort: number;
  databaseUrl: string;
  printerName: string;
  silentPrint: boolean;
  paperWidthMm: 80 | 58;
}

const DEFAULT_CONFIG: DesktopConfig = {
  mode: 'local',
  lanServerUrl: 'http://192.168.1.100:8000',
  localPort: 18420,
  databaseUrl: '',
  printerName: '',
  silentPrint: false,
  paperWidthMm: 80,
};

const MIME_TYPES: Record<string, string> = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'application/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.woff': 'font/woff',
  '.woff2': 'font/woff2',
  '.ttf': 'font/ttf',
  '.ico': 'image/x-icon',
};

let mainWindow: BrowserWindow | null = null;
let tray: Tray | null = null;
let backendProc: ChildProcess | null = null;
let loopbackServer: http.Server | null = null;
let loopbackPort = 0;
let isQuitting = false;

function getUserDataDirs() {
  const userData = app.getPath('userData');
  const dataDir = path.join(userData, 'data');
  const backupDir = path.join(userData, 'backups');
  const logDir = path.join(userData, 'logs');
  for (const dir of [userData, dataDir, backupDir, logDir]) {
    fs.mkdirSync(dir, { recursive: true });
  }
  return { userData, dataDir, backupDir, logDir };
}

function getConfigPath(): string {
  return path.join(app.getPath('userData'), 'desktop-config.json');
}

function loadConfig(): DesktopConfig {
  try {
    const raw = fs.readFileSync(getConfigPath(), 'utf-8');
    const parsed = JSON.parse(raw);
    return {
      ...DEFAULT_CONFIG,
      ...parsed,
      mode: parsed.mode === 'lan' ? 'lan' : 'local',
      paperWidthMm: parsed.paperWidthMm === 58 ? 58 : 80,
      localPort: Number(parsed.localPort) > 1024 ? Number(parsed.localPort) : DEFAULT_CONFIG.localPort,
    };
  } catch {
    return { ...DEFAULT_CONFIG };
  }
}

function saveConfig(partial: Partial<DesktopConfig>): DesktopConfig {
  const current = loadConfig();
  const next: DesktopConfig = {
    ...current,
    ...partial,
    mode: (partial.mode ?? current.mode) === 'lan' ? 'lan' : 'local',
    paperWidthMm: (partial.paperWidthMm ?? current.paperWidthMm) === 58 ? 58 : 80,
    lanServerUrl: String(partial.lanServerUrl ?? current.lanServerUrl).trim().replace(/\/+$/, ''),
  };
  fs.mkdirSync(path.dirname(getConfigPath()), { recursive: true });
  fs.writeFileSync(getConfigPath(), JSON.stringify(next, null, 2), 'utf-8');
  return next;
}

function ensureSecretKey(dataDir: string): string {
  const keyFile = path.join(dataDir, '.secret_key');
  try {
    if (fs.existsSync(keyFile)) {
      const existing = fs.readFileSync(keyFile, 'utf-8').trim();
      if (existing.length >= 32) return existing;
    }
  } catch {
    // regenerate below
  }
  const generated = crypto.randomBytes(48).toString('base64url');
  fs.writeFileSync(keyFile, generated, { mode: 0o600 });
  return generated;
}

function resolvePaths() {
  if (app.isPackaged) {
    return {
      frontendDist: path.join(process.resourcesPath, 'frontend'),
      backendRoot: path.join(process.resourcesPath, 'backend'),
    };
  }
  const repoRoot = path.resolve(__dirname, '..', '..');
  return {
    frontendDist: path.join(repoRoot, 'frontend', 'dist'),
    backendRoot: path.join(repoRoot, 'backend'),
  };
}

function resolvePythonExecutable(backendRoot: string): string {
  const candidates = [
    path.join(backendRoot, '.venv', 'Scripts', 'python.exe'),
    path.join(backendRoot, '.venv', 'bin', 'python'),
    process.env.PHARMACORE_PYTHON || '',
    process.platform === 'win32' ? 'python' : 'python3',
  ].filter(Boolean);

  for (const c of candidates) {
    if (c.includes(path.sep) && fs.existsSync(c)) return c;
  }
  return process.platform === 'win32' ? 'python' : 'python3';
}

async function httpHealthCheck(targetBaseUrl: string, timeoutMs = 4000): Promise<{ ok: boolean; latencyMs: number; detail?: string }> {
  const started = Date.now();
  return new Promise((resolve) => {
    try {
      const u = new URL('/api/health', targetBaseUrl);
      const client = u.protocol === 'https:' ? https : http;
      const req = client.get(u, { timeout: timeoutMs }, (res) => {
        let body = '';
        res.on('data', (chunk) => { body += chunk; });
        res.on('end', () => {
          resolve({
            ok: (res.statusCode ?? 500) >= 200 && (res.statusCode ?? 500) < 300,
            latencyMs: Date.now() - started,
            detail: body.slice(0, 200),
          });
        });
      });
      req.on('error', (err) => resolve({ ok: false, latencyMs: Date.now() - started, detail: err.message }));
      req.on('timeout', () => {
        req.destroy();
        resolve({ ok: false, latencyMs: Date.now() - started, detail: 'Connection timed out' });
      });
    } catch (err: any) {
      resolve({ ok: false, latencyMs: Date.now() - started, detail: err?.message || 'Invalid URL' });
    }
  });
}

function stopLocalBackend(): Promise<void> {
  return new Promise((resolve) => {
    const proc = backendProc;
    backendProc = null;
    if (!proc || proc.killed) {
      resolve();
      return;
    }
    const timer = setTimeout(() => {
      try {
        if (process.platform === 'win32' && proc.pid) {
          spawn('taskkill', ['/pid', String(proc.pid), '/f', '/t'], { windowsHide: true });
        } else {
          proc.kill('SIGKILL');
        }
      } catch {
        // ignore
      }
      resolve();
    }, 3000);
    proc.once('exit', () => {
      clearTimeout(timer);
      resolve();
    });
    try {
      proc.kill();
    } catch {
      clearTimeout(timer);
      resolve();
    }
  });
}

async function startLocalBackend(cfg: DesktopConfig): Promise<void> {
  await stopLocalBackend();
  if (cfg.mode !== 'local') return;

  const { backendRoot } = resolvePaths();
  const { dataDir, backupDir, logDir } = getUserDataDirs();
  const py = resolvePythonExecutable(backendRoot);
  const logFile = path.join(logDir, 'backend.log');
  const logStream = fs.createWriteStream(logFile, { flags: 'a' });
  const dbPath = path.join(dataDir, 'pharmacore.db').replace(/\\/g, '/');

  const env: Record<string, string> = {
    ...(process.env as Record<string, string>),
    PHARMACORE_DATA_DIR: dataDir,
    PHARMACORE_BACKUP_DIR: backupDir,
    PHARMACORE_SECRET_KEY: process.env.PHARMACORE_SECRET_KEY || ensureSecretKey(dataDir),
    PHARMACORE_DEMO_DATA: process.env.PHARMACORE_DEMO_DATA ?? '1',
    DATABASE_URL: cfg.databaseUrl.trim() || `sqlite:///${dbPath}`,
    PYTHONUNBUFFERED: '1',
  };

  backendProc = spawn(py, ['-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', String(cfg.localPort)], {
    cwd: backendRoot,
    env,
    windowsHide: true,
    stdio: ['ignore', 'pipe', 'pipe'],
  });

  backendProc.stdout?.pipe(logStream);
  backendProc.stderr?.pipe(logStream);

  const localUrl = `http://127.0.0.1:${cfg.localPort}`;
  for (let i = 0; i < 60; i++) {
    const check = await httpHealthCheck(localUrl, 800);
    if (check.ok) return;
    await new Promise((r) => setTimeout(r, 500));
  }
  throw new Error(`FastAPI local engine did not respond on ${localUrl}/api/health within 30s. Check logs at ${logFile}`);
}

function getActiveApiTarget(cfg: DesktopConfig): string {
  if (cfg.mode === 'lan' && cfg.lanServerUrl) {
    return cfg.lanServerUrl;
  }
  return `http://127.0.0.1:${cfg.localPort}`;
}

function startLoopbackServer(): Promise<number> {
  if (loopbackServer && loopbackPort > 0) {
    return Promise.resolve(loopbackPort);
  }
  const { frontendDist } = resolvePaths();

  return new Promise((resolve, reject) => {
    const server = http.createServer((req, res) => {
      const reqUrl = req.url || '/';
      if (reqUrl.startsWith('/api/') || reqUrl === '/api' || reqUrl === '/openapi.json' || reqUrl === '/docs') {
        const cfg = loadConfig();
        const targetBase = getActiveApiTarget(cfg);
        let target: URL;
        try {
          target = new URL(reqUrl, targetBase);
        } catch {
          res.writeHead(502, { 'Content-Type': 'application/json' });
          res.end(JSON.stringify({ detail: 'Invalid backend server URL configured.' }));
          return;
        }
        const client = target.protocol === 'https:' ? https : http;
        const headers = { ...req.headers, host: target.host };
        const proxyReq = client.request(
          target,
          { method: req.method, headers },
          (proxyRes) => {
            res.writeHead(proxyRes.statusCode || 502, proxyRes.headers);
            proxyRes.pipe(res);
          }
        );
        proxyReq.on('error', (err) => {
          if (!res.headersSent) {
            res.writeHead(502, { 'Content-Type': 'application/json; charset=utf-8' });
            res.end(JSON.stringify({ detail: `Backend unreachable (${targetBase}): ${err.message}` }));
          }
        });
        req.pipe(proxyReq);
        return;
      }

      // Serve compiled Vite SPA from frontend/dist
      const cleanPath = decodeURIComponent(reqUrl.split('?')[0]);
      const rel = cleanPath === '/' ? 'index.html' : cleanPath.replace(/^\/+/, '');
      let filePath = path.join(frontendDist, rel);
      if (!filePath.startsWith(frontendDist) || !fs.existsSync(filePath) || fs.statSync(filePath).isDirectory()) {
        filePath = path.join(frontendDist, 'index.html');
      }
      if (!fs.existsSync(filePath)) {
        res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
        res.end('frontend/dist not found. Run "cd frontend && npm.cmd run build" first.');
        return;
      }
      const ext = path.extname(filePath).toLowerCase();
      res.writeHead(200, { 'Content-Type': MIME_TYPES[ext] || 'application/octet-stream' });
      fs.createReadStream(filePath).pipe(res);
    });

    server.on('error', reject);
    // Listen on port 0 (or fixed 18421 fallback) on loopback so localStorage origin persists across restarts
    server.listen(18421, '127.0.0.1', () => {
      const addr = server.address();
      loopbackServer = server;
      loopbackPort = typeof addr === 'object' && addr ? addr.port : 18421;
      resolve(loopbackPort);
    });
    server.once('error', () => {
      // Fallback to ephemeral port if 18421 is occupied
      server.listen(0, '127.0.0.1', () => {
        const addr = server.address();
        loopbackServer = server;
        loopbackPort = typeof addr === 'object' && addr ? addr.port : 0;
        resolve(loopbackPort);
      });
    });
  });
}

function splashDataUrl(messageAr: string, messageEn: string): string {
  const html = `<!doctype html><html dir="rtl" lang="ar"><head><meta charset="utf-8"><style>
    body{margin:0;height:100vh;display:flex;align-items:center;justify-content:center;background:#08171e;color:#ecf4f7;font-family:system-ui,sans-serif}
    .card{text-align:center;padding:36px 44px;border-radius:24px;background:#101d24;border:1px solid #223642;box-shadow:0 20px 50px rgba(0,0,0,.45)}
    .pill{display:inline-block;padding:6px 14px;border-radius:999px;background:#0f766e33;color:#5eead4;font-size:12px;font-weight:700;margin-bottom:14px}
    h1{margin:0 0 8px;font-size:24px}p{margin:0;color:#9bb5c2;font-size:14px}
  </style></head><body><div class="card"><div class="pill">PharmaCore ERP v2.0</div><h1>${messageAr}</h1><p>${messageEn}</p></div></body></html>`;
  return `data:text/html;charset=utf-8,${encodeURIComponent(html)}`;
}

function createTrayIcon() {
  // Minimal 16x16 clinical teal PNG icon so Tray works with zero external file dependencies
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32" viewBox="0 0 32 32"><rect width="32" height="32" rx="8" fill="#0f766e"/><path d="M16 7v18M7 16h18" stroke="#ffffff" stroke-width="4" stroke-linecap="round"/></svg>`;
  return nativeImage.createFromDataURL(`data:image/svg+xml;base64,${Buffer.from(svg).toString('base64')}`);
}

function setupTray() {
  if (tray) return;
  try {
    tray = new Tray(createTrayIcon());
    tray.setToolTip('PharmaCore ERP Desktop');
    tray.setContextMenu(
      Menu.buildFromTemplate([
        { label: 'فتح فارما كور / Open PharmaCore', click: () => { mainWindow?.show(); mainWindow?.focus(); } },
        { label: 'مجلد النسخ الاحتياطي / Backups Folder', click: () => { shell.openPath(getUserDataDirs().backupDir); } },
        { type: 'separator' },
        { label: 'إغلاق نهائي / Quit', click: () => { isQuitting = true; app.quit(); } },
      ])
    );
    tray.on('double-click', () => {
      mainWindow?.show();
      mainWindow?.focus();
    });
  } catch {
    // Tray optional in headless Linux/CI environments
  }
}

function registerIpc() {
  ipcMain.handle('pharmacore:get-config', () => loadConfig());
  ipcMain.handle('pharmacore:save-config', async (_e, partial: Partial<DesktopConfig>) => {
    const prev = loadConfig();
    const next = saveConfig(partial || {});
    if (next.mode === 'local' && (prev.mode !== 'local' || prev.localPort !== next.localPort || prev.databaseUrl !== next.databaseUrl)) {
      await startLocalBackend(next);
    } else if (next.mode === 'lan' && prev.mode === 'local') {
      await stopLocalBackend();
    }
    return next;
  });
  ipcMain.handle('pharmacore:list-printers', async () => {
    if (!mainWindow) return [];
    const list = await mainWindow.webContents.getPrintersAsync();
    return list.map((p) => ({ name: p.name, displayName: p.displayName || p.name, isDefault: p.isDefault }));
  });
  ipcMain.handle('pharmacore:print-silent', async (_e, opts: { deviceName?: string; copies?: number }) => {
    if (!mainWindow) return { ok: false, error: 'Window unavailable' };
    const cfg = loadConfig();
    const deviceName = opts?.deviceName || cfg.printerName || undefined;
    return new Promise((resolve) => {
      mainWindow!.webContents.print(
        {
          silent: true,
          printBackground: true,
          deviceName,
          copies: Math.max(1, Math.min(10, Number(opts?.copies || 1))),
          margins: { marginType: 'none' },
        },
        (success, failureReason) => {
          resolve(success ? { ok: true } : { ok: false, error: failureReason || 'Print cancelled or failed' });
        }
      );
    });
  });
  ipcMain.handle('pharmacore:open-path', async (_e, target: 'backups' | 'logs' | 'data') => {
    const dirs = getUserDataDirs();
    const map = { backups: dirs.backupDir, logs: dirs.logDir, data: dirs.dataDir };
    const err = await shell.openPath(map[target] || dirs.backupDir);
    return err ? { ok: false, error: err } : { ok: true };
  });
  ipcMain.handle('pharmacore:check-connection', async (_e, serverUrl: string) => {
    return httpHealthCheck(serverUrl, 5000);
  });
  ipcMain.handle('pharmacore:restart-backend', async () => {
    try {
      await startLocalBackend(loadConfig());
      return { ok: true };
    } catch (err: any) {
      return { ok: false, error: err?.message || 'Failed to start backend' };
    }
  });
}

async function createMainWindow() {
  mainWindow = new BrowserWindow({
    width: 1400,
    height: 900,
    minWidth: 1024,
    minHeight: 700,
    title: 'PharmaCore ERP',
    backgroundColor: '#08171e',
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: false,
    },
  });

  mainWindow.on('close', (e) => {
    if (!isQuitting && tray) {
      e.preventDefault();
      mainWindow?.hide();
    }
  });

  await mainWindow.loadURL(splashDataUrl('جاري تشغيل محرك فارما كور...', 'Starting PharmaCore engine & database...'));

  const cfg = loadConfig();
  const port = await startLoopbackServer();
  try {
    if (cfg.mode === 'local') {
      await startLocalBackend(cfg);
    }
    await mainWindow.loadURL(`http://127.0.0.1:${port}/`);
  } catch (err: any) {
    await mainWindow.loadURL(
      splashDataUrl('تعذر تشغيل الخادم المحلي — يمكنك ضبط وضع الشبكة', String(err?.message || err))
    );
  }
}

const gotLock = app.requestSingleInstanceLock();
if (!gotLock) {
  app.quit();
} else {
  app.on('second-instance', () => {
    if (mainWindow) {
      if (!mainWindow.isVisible()) mainWindow.show();
      if (mainWindow.isMinimized()) mainWindow.restore();
      mainWindow.focus();
    }
  });

  app.whenReady().then(async () => {
    registerIpc();
    setupTray();
    await createMainWindow();
  });

  app.on('before-quit', async () => {
    isQuitting = true;
    await stopLocalBackend();
    if (loopbackServer) {
      loopbackServer.close();
      loopbackServer = null;
    }
  });

  app.on('window-all-closed', () => {
    if (process.platform !== 'darwin' && isQuitting) {
      app.quit();
    }
  });
}
