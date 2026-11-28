#!/usr/bin/env node
// One-shot codemod for the feature-sliced reorganisation of frontend/src.
//
//   node scripts/codemod-imports.mjs [--dry]
//
// 1. Builds an oldPath -> newPath map for every file under src/ (see `destFor`).
// 2. Resolves every relative specifier in every source file against the file's OLD directory
//    (.ts, .tsx, /index.ts, /index.tsx or an exact asset path) and rewrites it to `@/<newpath>`.
//    Covers import / export ... from, dynamic import() and React.lazy, vi.mock / vi.importActual
//    (and doMock, unmock, importMock, requireActual), side-effect imports, and CSS/asset imports.
// 3. `git mv`s the files and writes the rewritten contents.
//
// It is intended to run once on the pre-refactor tree; afterwards all imports are alias based.
import { execFileSync } from 'node:child_process';
import { existsSync, mkdirSync, readFileSync, readdirSync, statSync, writeFileSync } from 'node:fs';
import { dirname, extname, join, posix, relative, sep } from 'node:path';
import { fileURLToPath } from 'node:url';

const SRC = join(dirname(fileURLToPath(import.meta.url)), '..', 'src');
const DRY = process.argv.includes('--dry');
const toPosix = (p) => p.split(sep).join('/');

// ---- destination rules -------------------------------------------------------------------
// Key = first dot-segment of the file name (so `HoursPage.cancel.test.tsx` follows `HoursPage`).
const SHARED = {
  api: 'shared/api',
  i18n: 'shared/i18n', dateFormat: 'shared/i18n', formatHours: 'shared/i18n', localDate: 'shared/i18n',
  na: 'shared/i18n', review: 'shared/i18n',
  csvCell: 'shared/lib', searchText: 'shared/lib', gs1Parser: 'shared/lib', userDrafts: 'shared/lib',
  desktop: 'shared/lib',
  hooks: 'shared/hooks', useAbortSignal: 'shared/hooks', useSubmitGuard: 'shared/hooks',
  useDialogA11y: 'shared/hooks',
  DialogBox: 'shared/ui', Skeleton: 'shared/ui', MedImage: 'shared/ui',
};
// App shell. Layout composes auth/hr/notifications modules and LoadError reads AppContext, so
// both live in app/ (shared/ must never depend on app/ or modules/).
const APP = {
  App: 'app', ErrorBoundary: 'app', Layout: 'app', ThemeToggle: 'app',
  AppContext: 'app/providers', ToastLive: 'app/providers',
  LoadError: 'app/ui',
  // cross-module guard / source-scanning tests
  PagesCancel: 'app', TableScope: 'app', noRawLocale: 'app', 'InventoryCustomers': 'app',
};
const MODULES = {
  auth: ['LoginView', 'ChangePasswordModal', 'SetPinModal', 'SwitchUserModal', 'IdleLock', 'PinNudge', 'sharedDevice'],
  dashboard: ['DashboardPage', 'OwnerKpiPanel', 'OwnerDigestPage', 'FirstDayChecklist', 'FirstStepsChecklist', 'SetupWizard', 'HelpGuideModal'],
  notifications: ['NotificationBell', 'NotificationsPage'],
  pos: ['POSPage', 'posMath', 'POSReceiptModal', 'POSReturnModal', 'POSSalesHistoryTable', 'ReturnInvoice'],
  catalog: ['MedicinesPage', 'BarcodeStudioPage', 'AlternativesModal', 'ClinicalAlertsBanner'],
  inventory: ['InventoryPage', 'ExpirationsPage', 'ShortageModal', 'ProductMovement'],
  purchasing: ['SuppliersPage'],
  customers: ['CustomersPage', 'RefillRadarPanel'],
  finance: ['FinancePage', 'ProfitLoss'],
  shifts: ['ShiftsPage', 'DailyClosing'],
  hr: ['EmployeesPage', 'RotaPage', 'RotaCompare', 'MyRota', 'PayslipButton', 'AdvancesPage', 'HoursPage', 'SessionHoursPanel', 'OnNowPanel', 'WhoIsOn'],
  reports: ['ReportsPage'],
  platform: ['SettingsPage', 'SecurityBackupPage', 'SystemHealthPanel', 'SystemHealthDownload', 'BranchesPage', 'BranchOwnerPanel'],
};
const MODULE_OF = {};
for (const [m, names] of Object.entries(MODULES)) for (const n of names) MODULE_OF[n] = m;

const ROOT_KEEP = new Set(['main.tsx', 'index.css', 'vite-env.d.ts']);

/** old path (posix, relative to src, with extension) -> new path, or null if the file stays. */
export function destFor(old) {
  if (ROOT_KEEP.has(old) || old.startsWith('test/')) return null;
  if (old === 'types.ts') return 'shared/types/index.ts';
  const base = posix.basename(old);
  const key = base.split('.')[0];
  const isTest = /\.test\.tsx?$/.test(base);
  if (SHARED[key]) return `${SHARED[key]}/${base}`;
  if (APP[key]) return `${APP[key]}/${base}`;
  const m = MODULE_OF[key];
  if (!m) throw new Error(`no destination for ${old}`);
  const sub = /Page$/.test(key) ? 'pages' : /^(posMath|sharedDevice)$/.test(key) ? 'lib' : 'components';
  return `modules/${m}/${sub}/${base}`;
}

// ---- file walking ------------------------------------------------------------------------
function walk(dir, out = []) {
  for (const e of readdirSync(dir)) {
    const p = join(dir, e);
    if (statSync(p).isDirectory()) walk(p, out);
    else out.push(toPosix(relative(SRC, p)));
  }
  return out;
}
const isSource = (f) => /\.(ts|tsx|mts|js|jsx)$/.test(f);

const files = walk(SRC);
const moveMap = new Map(); // old -> new (final location of every file, unchanged files map to themselves)
for (const f of files) moveMap.set(f, destFor(f) ?? f);

function resolveOld(fromOld, spec) {
  const base = posix.normalize(posix.join(posix.dirname(fromOld), spec));
  const cands = [base + '.ts', base + '.tsx', base + '/index.ts', base + '/index.tsx', base];
  return cands.find((c) => moveMap.has(c));
}

function aliasFor(newPath) {
  const ext = extname(newPath);
  if (ext === '.ts' || ext === '.tsx') {
    let p = newPath.slice(0, -ext.length);
    if (p.endsWith('/index')) p = p.slice(0, -'/index'.length);
    return '@/' + p;
  }
  return '@/' + newPath; // css / assets keep their extension
}

const SPEC = new RegExp(
  String.raw`(\bfrom\s*|\bimport\s*\(\s*|\bimport\s+|\bvi\.(?:mock|doMock|unmock|importActual|importMock|requireActual)(?:<[^>]*>)?\(\s*|\brequire\(\s*)(['"])(\.{1,2}(?:/[^'"]*)?)\2`,
  'g',
);

const rewrites = [];
let unresolved = 0;
for (const f of files.filter(isSource)) {
  const text = readFileSync(join(SRC, f), 'utf8');
  const out = text.replace(SPEC, (all, pre, q, spec) => {
    const target = resolveOld(f, spec);
    if (!target) {
      unresolved++;
      console.warn(`UNRESOLVED ${f}: ${spec}`);
      return all;
    }
    return `${pre}${q}${aliasFor(moveMap.get(target))}${q}`;
  });
  rewrites.push([f, out, out !== text]);
}

// ---- apply -------------------------------------------------------------------------------
const git = (...a) => execFileSync('git', a, { cwd: SRC, stdio: 'inherit' });
let moved = 0;
for (const [oldP, newP] of moveMap) {
  if (oldP === newP) continue;
  moved++;
  if (DRY) { console.log(`${oldP} -> ${newP}`); continue; }
  mkdirSync(dirname(join(SRC, newP)), { recursive: true });
  git('mv', oldP, newP);
}
let changed = 0;
if (!DRY) {
  for (const [oldP, out, dirty] of rewrites) {
    if (!dirty) continue;
    changed++;
    writeFileSync(join(SRC, moveMap.get(oldP)), out);
  }
}
console.log(`${DRY ? '[dry] ' : ''}moved ${moved} files, rewrote ${DRY ? rewrites.filter((r) => r[2]).length : changed}, unresolved ${unresolved}`);
if (unresolved) process.exitCode = 1;
