import React, { useEffect, useMemo, useRef, useState } from 'react';
import { ShieldCheck, DatabaseBackup, Download, RotateCcw, FileText, FileDown, FileSpreadsheet, X, Archive, BadgeCheck } from 'lucide-react';
import { apiDownload, apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { useSubmitGuard } from '@/shared/hooks/useSubmitGuard';
import { formatDate, formatNum } from '@/shared/i18n/i18n';
import SystemHealthPanel from '@/modules/platform/components/SystemHealthPanel';
import { FirstDayChecklist } from '@/modules/dashboard/components/FirstDayChecklist';

const ACTION_LABELS: Record<string, { en: string; ar: string }> = {
  LOGIN_SUCCESS: { en: 'Login', ar: 'تسجيل دخول' },
  LOGIN_FAILED: { en: 'Failed login', ar: 'محاولة دخول فاشلة' },
  LOGOUT: { en: 'Logout', ar: 'تسجيل خروج' },
  PASSWORD_CHANGED: { en: 'Password changed', ar: 'تغيير كلمة السر' },
  PIN_SET: { en: 'PIN set', ar: 'تعيين PIN' },
  USER_CREATED: { en: 'User created', ar: 'إنشاء موظف' },
  USER_UPDATED: { en: 'User updated', ar: 'تعديل موظف' },
  USER_PERMISSIONS_UPDATED: { en: 'Permissions updated', ar: 'تعديل صلاحيات' },
  SALE_CREATED: { en: 'Sale', ar: 'فاتورة بيع' },
  SALE_REFUNDED: { en: 'Refund', ar: 'مرتجع' },
  SHIFT_OPENED: { en: 'Shift opened', ar: 'فتح شفت' },
  SHIFT_CLOSED: { en: 'Shift closed', ar: 'قفل شفت' },
  SHIFT_REOPENED: { en: 'Shift reopened', ar: 'إعادة فتح شفت' },
  SHIFT_HANDOVER: { en: 'Drawer handover', ar: 'تسليم درج' },
  MEDICINE_PRICE_CHANGED: { en: 'Price change', ar: 'تغيير سعر' },
  EXPENSE_RECORDED: { en: 'Expense recorded', ar: 'تسجيل مصروف' },
  EXPENSE_UPDATED: { en: 'Expense updated', ar: 'تعديل مصروف' },
  EXPENSE_DELETED: { en: 'Expense deleted', ar: 'حذف مصروف' },
  SUPPLIER_PAYMENT: { en: 'Supplier payment', ar: 'دفعة مورد' },
  PO_CREATED: { en: 'Purchase order', ar: 'أمر شراء' },
  ATTENDANCE_CORRECTED: { en: 'Attendance corrected', ar: 'تصحيح حضور' },
  BRANCH_CREATED: { en: 'Branch created', ar: 'إنشاء فرع' },
  SETTINGS_UPDATED: { en: 'Settings updated', ar: 'تعديل إعدادات' },
  DATABASE_BACKUP: { en: 'Backup created', ar: 'نسخة احتياطية' },
  DATA_EXPORTED: { en: 'Full data export', ar: 'تصدير كل البيانات' },
  DATABASE_RESTORED: { en: 'Backup restored', ar: 'استعادة نسخة' },
  BACKUP_DOWNLOADED: { en: 'Backup downloaded', ar: 'تنزيل نسخة احتياطية' },
  STOCK_TRANSFER: { en: 'Stock transfer', ar: 'تحويل مخزون' },
  ACCESS_DENIED: { en: 'Access refused', ar: 'محاولة دخول مرفوضة' },
  USER_DEACTIVATED: { en: 'Employee deactivated', ar: 'إيقاف موظف' },
  USER_REACTIVATED: { en: 'Employee reactivated', ar: 'إعادة تفعيل موظف' },
  USER_BRANCH_CHANGED: { en: 'Employee moved branch', ar: 'نقل موظف لفرع آخر' },
  SYSTEM_INITIALIZED: { en: 'System initialized', ar: 'تهيئة النظام' },
};
const actionLabel = (action: string, ar: boolean) => {
  const hit = ACTION_LABELS[action];
  return hit ? (ar ? hit.ar : hit.en) : action;
};

const PAGE_SIZE = 50;

export const SecurityBackupPage: React.FC = () => {
  const { lang, notify, branches, pick } = useApp();
  const guard = useSubmitGuard();
  const ar = lang === 'ar';
  const branchName = (id?: number | null) => {
    const b = id ? branches.find((x) => x.id === id) : null;
    return b ? pick(b.name_en, b.name_ar) : '-';
  };
  const [logs, setLogs] = useState<any[]>([]);
  const [backups, setBackups] = useState<any[]>([]);
  const [fGroup, setFGroup] = useState('');
  const [fAction, setFAction] = useState('');
  const [fSeverity, setFSeverity] = useState('');
  const [fUser, setFUser] = useState('');
  const [fBranch, setFBranch] = useState('');
  const [fQ, setFQ] = useState('');
  const [fFrom, setFFrom] = useState('');
  const [fTo, setFTo] = useState('');
  const [hasMore, setHasMore] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [detail, setDetail] = useState<any>(null);

  const buildQs = (extra?: Record<string, string>) => {
    const qs = new URLSearchParams();
    if (fGroup) qs.set('group', fGroup);
    if (fAction) qs.set('action', fAction);
    if (fSeverity) qs.set('severity', fSeverity);
    if (fUser) qs.set('username', fUser);
    if (fBranch) qs.set('branch_id', fBranch);
    if (fQ) qs.set('q', fQ);
    if (fFrom) qs.set('date_from', fFrom);
    if (fTo) qs.set('date_to', fTo);
    if (extra) Object.entries(extra).forEach(([k, v]) => qs.set(k, v));
    return qs.toString();
  };

  // Each load gets a number; only the newest one may write state, so a slow older response
  // (a previous filter) can never replace the list the person is looking at.
  const loadSeq = useRef(0);
  const load = async () => {
    const mine = ++loadSeq.current;
    try {
      const [l, b] = await Promise.all([
        apiRequest<any[]>(`/api/security/audit-logs?${buildQs({ limit: String(PAGE_SIZE) })}`),
        apiRequest<any[]>('/api/security/backups'),
      ]);
      if (mine !== loadSeq.current) return;
      setLogs(l);
      setHasMore(l.length >= PAGE_SIZE);
      setBackups(b);
    } catch (err: any) {
      if (mine === loadSeq.current) notify(err.message, 'error');
    }
  };

  const download = async (path: string, filename: string) => {
    try {
      await apiDownload(path, filename);
    } catch (err: any) {
      notify(err.message, 'error');
    }
  };

  const loadMore = async () => {
    if (!logs.length) return;
    setLoadingMore(true);
    try {
      const seqAtStart = loadSeq.current;
      const older = await apiRequest<any[]>(`/api/security/audit-logs?${buildQs({ limit: String(PAGE_SIZE), before_id: String(logs[logs.length - 1].id) })}`);
      if (seqAtStart !== loadSeq.current) return; // filters changed while this page was loading
      setLogs((prev) => [...prev, ...older]);
      setHasMore(older.length >= PAGE_SIZE);
    } catch (err: any) {
      notify(err.message, 'error');
    } finally {
      setLoadingMore(false);
    }
  };

  useEffect(() => {
    load();
  }, [fGroup, fAction, fSeverity, fBranch, fFrom, fTo]);

  const knownActions = useMemo(() => {
    const seen = new Set<string>();
    logs.forEach((l) => seen.add(l.action));
    Object.keys(ACTION_LABELS).forEach((a) => seen.add(a));
    return [...seen].sort();
  }, [logs]);

  const createBackup = () => {
    return guard(async () => {
      try {
        const res = await apiRequest<{ filename: string; size_kb: number }>('/api/security/backup', { method: 'POST' });
        notify(lang === 'ar'
          ? `تم إنشاء نسخة احتياطية: \u2066${res.filename}\u2069 (${formatNum(res.size_kb, lang)} ك.ب)`
          : `Database backup created: ${res.filename} (${formatNum(res.size_kb, lang)} KB)`);
        load();
      } catch (err: any) {
        notify(err.message, 'error');
      }
    });
  };

  const [exporting, setExporting] = useState(false);
  const exportAll = async () => {
    setExporting(true);
    try {
      await apiDownload('/api/admin/export/full', 'pharmacore_export.zip');
      notify(lang === 'ar' ? 'تم تحميل ملف التصدير (ZIP). الملف فيه بيانات الصيدلية كاملة، احفظه في مكان آمن.' : 'Export downloaded (ZIP). It holds all pharmacy data, keep it somewhere safe.');
      load();
    } catch (err: any) {
      notify(err.message, 'error');
    } finally {
      setExporting(false);
    }
  };

  const [checkedCount, setCheckedCount] = useState(0);
  const [checking, setChecking] = useState<string | null>(null);
  // The dry run is the only way to know a snapshot will open before a restore replaces the database;
  // it is also what the first-day checklist counts (BACKUP_DRY_RUN in the audit trail).
  const checkBackup = (filename: string) => {
    return guard(async () => {
      setChecking(filename);
      try {
        const res = await apiRequest<{ tables?: string[]; counts?: Record<string, number> }>(
          `/api/security/restore/${encodeURIComponent(filename)}/dry-run`, { method: 'POST' },
        );
        const tables = res.tables?.length ?? 0;
        const users = res.counts?.users ?? 0;
        notify(lang === 'ar'
          ? `النسخة سليمة: ${formatNum(tables, lang)} جدول، ${formatNum(users, lang)} مستخدم. مفيش حاجة اتغيرت.`
          : `Backup is good: ${formatNum(tables, lang)} tables, ${formatNum(users, lang)} users. Nothing was changed.`);
        setCheckedCount((n) => n + 1);
        load();
      } catch (err: any) {
        notify(err.message, 'error');
      } finally {
        setChecking(null);
      }
    });
  };

  const restoreBackup = (filename: string) => {
    if (!window.confirm(lang === 'ar'
      ? `استعادة من \u2066${filename}\u2069؟ هيتبدل كل قاعدة البيانات الحالية (بيتحفظ نسخة أمان).`
      : `Restore ${filename}? The whole current database will be replaced (a safety copy is kept).`)) return;
    return guard(async () => {
      try {
        // The server asks for the exact filename back, so a restore can never fire by accident.
        const res = await apiRequest<{ schema_upgraded?: boolean; schema_needs_upgrade?: boolean; safety_backup?: string }>(
          `/api/security/restore/${encodeURIComponent(filename)}`,
          { method: 'POST', body: JSON.stringify({ confirm: filename }) },
        );
        if (res?.schema_needs_upgrade) {
          // The copy is from an older version and could not be brought up to this code: say it plainly,
          // because the app will not answer until it is upgraded, and name the way back.
          notify(lang === 'ar'
            ? `تمت الاستعادة من \u2066${filename}\u2069 لكن النسخة دي من إصدار أقدم ومقدرناش نحدّثها تلقائياً، والنظام مش هيشتغل عليها. النسخة اللي قبل الاستعادة محفوظة باسم \u2066${res.safety_backup ?? ''}\u2069. حدّث قاعدة البيانات (safe_upgrade) أو استرجع النسخة دي.`
            : `Restored ${filename}, but that copy is from an older version and could not be upgraded automatically; the app will not run on it. The database from before this restore is kept as ${res.safety_backup ?? ''}. Run the upgrade (safe_upgrade) or restore that copy.`, 'error');
          return;
        }
        const upgraded = res?.schema_upgraded
          ? (lang === 'ar' ? ' وتم تحديث قاعدة البيانات للإصدار الحالي' : ' and the database was upgraded to this version')
          : '';
        notify(lang === 'ar' ? `تمت الاستعادة من \u2066${filename}\u2069${upgraded}. جارٍ التحديث...` : `Restored ${filename}${upgraded}. Refreshing...`, 'info');
        setTimeout(() => window.location.reload(), 1000);
      } catch (err: any) {
        notify(err.message, 'error');
      }
    });
  };

  const sevBadge = (s: string) =>
    s === 'critical' || s === 'error'
      ? 'bg-rose-100 text-rose-800'
      : s === 'warning'
        ? 'bg-amber-100 text-amber-800'
        : 'bg-slate-100 text-slate-700';
  const sevLabel = (s: string) => (ar ? { info: 'معلومة', warning: 'تحذير', error: 'خطأ', critical: 'حرج' }[s] ?? s : s);

  return (
    <div className="space-y-6">
      {/* Backup Control */}
      <div className="bg-white rounded-2xl border border-slate-200 p-6 flex flex-wrap items-center justify-between gap-4">
        <div className="flex items-start gap-3">
          <div className="w-11 h-11 rounded-2xl bg-teal-50 text-teal-700 flex items-center justify-center shrink-0">
            <ShieldCheck className="w-6 h-6" />
          </div>
          <div>
            <h3 className="font-bold text-slate-900">{lang === 'ar' ? 'الأمان والنسخ الاحتياطي لقاعدة البيانات' : 'Security Controls & Database Backups'}</h3>
            <p className="text-xs text-slate-500 mt-0.5">
              {lang === 'ar'
                ? 'تشفير كلمات المرور PBKDF2-SHA256 • جلسات JWT • صلاحيات حسب الدور • سجل تدقيق كامل'
                : 'PBKDF2-SHA256 password hashing • JWT Session Auth • Role-Based Access Control • Full Audit Logging'}
            </p>
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            onClick={exportAll}
            disabled={exporting}
            data-testid="export-all"
            className="inline-flex items-center gap-2 px-4 py-2.5 min-h-10 rounded-xl bg-white border border-slate-200 hover:bg-slate-50 text-slate-800 text-xs font-bold cursor-pointer disabled:opacity-50"
          >
            <Archive className="w-4 h-4" />
            {exporting ? (lang === 'ar' ? 'جارٍ التجهيز...' : 'Preparing...') : (lang === 'ar' ? 'تصدير كل البيانات (ZIP)' : 'Export all data (ZIP)')}
          </button>
          <button
            onClick={createBackup}
            className="inline-flex items-center gap-2 px-4 py-2.5 min-h-10 rounded-xl bg-teal-700 hover:bg-teal-800 text-white text-xs font-bold cursor-pointer"
          >
            <DatabaseBackup className="w-4 h-4" />
            {lang === 'ar' ? 'إنشاء نسخة احتياطية الآن' : 'Create Backup Snapshot Now'}
          </button>
        </div>
      </div>

      <FirstDayChecklist refreshKey={backups.length + checkedCount} />

      <SystemHealthPanel refreshKey={backups.length + checkedCount} />

      {/* Backups List */}
      <div className="bg-white rounded-2xl border border-slate-200 p-5">
        <h4 className="font-bold text-sm text-slate-900 mb-3">{lang === 'ar' ? 'النسخ الاحتياطية المحفوظة' : 'Saved Database Backups'}</h4>
        {backups.length === 0 ? (
          <p className="text-xs text-slate-400">{lang === 'ar' ? 'لا توجد نسخ احتياطية حتى الآن. اضغط "إنشاء نسخة احتياطية الآن" بالأعلى.' : 'No backups created yet. Click "Create Backup Snapshot Now" above.'}</p>
        ) : (
          <div className="space-y-2">
            {backups.map((b) => (
              <div key={b.filename} className="p-3 rounded-xl bg-slate-50 flex flex-wrap items-center justify-between gap-2 text-xs">
                <div>
                  <div className="font-mono font-bold text-slate-800">{b.filename}</div>
                  <div className="text-slate-400">{formatNum(b.size_kb, lang)} {lang === 'ar' ? 'ك.ب' : 'KB'} • {formatDate(b.created_at, lang, true)}</div>
                </div>
                <div className="flex gap-2">
                  <button
                    onClick={() => checkBackup(b.filename)}
                    disabled={checking === b.filename}
                    className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg bg-white border border-teal-200 text-teal-800 font-bold cursor-pointer disabled:opacity-50"
                  >
                    <BadgeCheck className="w-3.5 h-3.5" /> {checking === b.filename ? (lang === 'ar' ? 'بيفحص...' : 'Checking...') : (lang === 'ar' ? 'فحص' : 'Check')}
                  </button>
                  <button
                    onClick={() => download(`/api/security/backup/download/${encodeURIComponent(b.filename)}`, b.filename)}
                    className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg bg-white border border-slate-200 font-bold text-slate-700 cursor-pointer"
                  >
                    <Download className="w-3.5 h-3.5" /> {lang === 'ar' ? 'تحميل' : 'Download'}
                  </button>
                  <button
                    onClick={() => restoreBackup(b.filename)}
                    className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg bg-amber-50 border border-amber-200 font-bold text-amber-800 cursor-pointer"
                  >
                    <RotateCcw className="w-3.5 h-3.5" /> {lang === 'ar' ? 'استعادة' : 'Restore'}
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Audit Logs */}
      <div className="bg-white rounded-2xl border border-slate-200 overflow-x-auto">
        <div className="p-4 border-b border-slate-100 flex flex-wrap items-center gap-2 font-bold text-sm">
          <FileText className="w-4 h-4 text-teal-700" />
          {lang === 'ar' ? 'سجل التدقيق والنشاطات الأمنية' : 'System Audit Trail'}
          <span className="ms-auto flex gap-1.5">
            <button
              onClick={() => download(`/api/security/audit-logs/export?${buildQs({ fmt: 'csv', lang })}`, 'pharmacore_audit_log.csv')}
              className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-white border border-slate-200 text-[11px] font-bold text-slate-700 cursor-pointer"
            >
              <FileDown className="w-3.5 h-3.5" /> CSV
            </button>
            <button
              onClick={() => download(`/api/security/audit-logs/export?${buildQs({ fmt: 'xlsx', lang })}`, 'pharmacore_audit_log.xlsx')}
              className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-emerald-700 hover:bg-emerald-800 text-white text-[11px] font-bold cursor-pointer"
            >
              <FileSpreadsheet className="w-3.5 h-3.5" /> Excel
            </button>
          </span>
        </div>
        <div className="p-3 border-b border-slate-100 flex flex-wrap gap-2 items-center text-xs">
          <select value={fGroup} onChange={(e) => setFGroup(e.target.value)} className="px-2 py-1.5 rounded-lg border border-slate-200 bg-white">
            <option value="">{lang === 'ar' ? 'كل الأنشطة' : 'All activity'}</option>
            <option value="sales">{lang === 'ar' ? 'المبيعات' : 'Sales'}</option>
            <option value="refunds">{lang === 'ar' ? 'المرتجعات' : 'Refunds'}</option>
            <option value="shifts">{lang === 'ar' ? 'الشفتات' : 'Shifts'}</option>
            <option value="prices">{lang === 'ar' ? 'تغيير الأسعار' : 'Price changes'}</option>
            <option value="staff">{lang === 'ar' ? 'الموظفين والدخول' : 'Staff and logins'}</option>
            <option value="sessions">{lang === 'ar' ? 'جلسات الجهاز (دخول/تبديل/قفل)' : 'Device sessions (login/switch/lock)'}</option>
            <option value="cashouts">{lang === 'ar' ? 'مصروفات الدرج وموافقات المالك' : 'Drawer cash-outs and approvals'}</option>
            <option value="denied">{lang === 'ar' ? 'محاولات مرفوضة' : 'Refused attempts'}</option>
            <option value="money">{lang === 'ar' ? 'المصروفات والموردين' : 'Money'}</option>
          </select>
          <select value={fAction} onChange={(e) => setFAction(e.target.value)} className="px-2 py-1.5 rounded-lg border border-slate-200 bg-white max-w-[150px]">
            <option value="">{lang === 'ar' ? 'كل الإجراءات' : 'All actions'}</option>
            {knownActions.map((a) => <option key={a} value={a}>{actionLabel(a, ar)}</option>)}
          </select>
          <select value={fSeverity} onChange={(e) => setFSeverity(e.target.value)} className="px-2 py-1.5 rounded-lg border border-slate-200 bg-white">
            <option value="">{lang === 'ar' ? 'كل المستويات' : 'All severities'}</option>
            <option value="info">{ar ? 'معلومة' : 'Info'}</option>
            <option value="warning">{ar ? 'تحذير' : 'Warning'}</option>
            <option value="error">{ar ? 'خطأ' : 'Error'}</option>
            <option value="critical">{ar ? 'حرج' : 'Critical'}</option>
          </select>
          {branches.length > 1 && (
          <select value={fBranch} onChange={(e) => setFBranch(e.target.value)} className="px-2 py-1.5 rounded-lg border border-slate-200 bg-white">
            <option value="">{lang === 'ar' ? 'كل الفروع' : 'All branches'}</option>
            {branches.map((b) => <option key={b.id} value={b.id}>{pick(b.name_en, b.name_ar)}</option>)}
          </select>
          )}
          <input value={fUser} onChange={(e) => setFUser(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && load()} placeholder={lang === 'ar' ? 'المستخدم' : 'Username'} className="px-2 py-1.5 rounded-lg border border-slate-200 w-28" />
          <input value={fQ} onChange={(e) => setFQ(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && load()} placeholder={lang === 'ar' ? 'بحث في التفاصيل' : 'Search details'} className="px-2 py-1.5 rounded-lg border border-slate-200 w-36" />
          <input type="date" value={fFrom} onChange={(e) => setFFrom(e.target.value)} className="px-2 py-1.5 rounded-lg border border-slate-200 bg-white" />
          <input type="date" value={fTo} onChange={(e) => setFTo(e.target.value)} className="px-2 py-1.5 rounded-lg border border-slate-200 bg-white" />
          <button onClick={load} className="px-3 py-1.5 rounded-lg bg-teal-700 text-white font-bold cursor-pointer">{lang === 'ar' ? 'بحث' : 'Search'}</button>
        </div>
        <table className="w-full text-xs">
          <thead className="bg-slate-50 text-slate-500 uppercase">
            <tr>
              <th className="px-4 py-2.5 text-start">{lang === 'ar' ? 'الوقت' : 'Time'}</th>
              <th className="px-4 py-2.5 text-start">{lang === 'ar' ? 'المستخدم' : 'User'}</th>
              <th className="px-4 py-2.5 text-start">{lang === 'ar' ? 'الإجراء' : 'Action'}</th>
              <th className="px-4 py-2.5 text-start hidden md:table-cell">{lang === 'ar' ? 'الفرع' : 'Branch'}</th>
              <th className="px-4 py-2.5 text-start hidden md:table-cell">{lang === 'ar' ? 'التفاصيل' : 'Details'}</th>
              <th className="px-4 py-2.5 text-start hidden md:table-cell">{lang === 'ar' ? 'الجلسة / IP' : 'Session / IP'}</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {logs.map((l) => (
              <tr key={l.id} onClick={() => setDetail(l)} className="hover:bg-slate-50 cursor-pointer">
                <td className="px-4 py-2.5 text-slate-400 whitespace-nowrap">{formatDate(l.created_at, lang, true)}</td>
                <td className="px-4 py-2.5 font-mono font-bold text-slate-700 whitespace-nowrap">{l.username}</td>
                <td className="px-4 py-2.5 whitespace-nowrap">
                  <span className={`px-2 py-0.5 rounded-full font-bold ${sevBadge(l.severity)}`}>
                    {actionLabel(l.action, ar)}
                  </span>
                </td>
                <td className="px-4 py-2.5 text-slate-500 whitespace-nowrap hidden md:table-cell">{branchName(l.branch_id)}</td>
                <td className="px-4 py-2.5 text-slate-600 hidden md:table-cell">{l.details}</td>
                <td className="px-4 py-2.5 font-mono text-slate-400 hidden md:table-cell">{l.session_id ? <span className="text-teal-700 font-bold" dir="ltr">#{l.session_id} </span> : null}{l.ip_address}</td>
              </tr>
            ))}
            {logs.length === 0 && (
              <tr><td colSpan={6} className="px-4 py-6 text-center text-slate-400">{lang === 'ar' ? 'لا توجد سجلات مطابقة' : 'No matching records'}</td></tr>
            )}
          </tbody>
        </table>
        {hasMore && (
          <div className="p-3 border-t border-slate-100 text-center">
            <button onClick={loadMore} disabled={loadingMore} className="px-4 py-2 rounded-xl border border-slate-200 text-xs font-bold cursor-pointer disabled:opacity-50">
              {loadingMore ? (ar ? 'جاري التحميل...' : 'Loading...') : (ar ? 'تحميل سجلات أقدم' : 'Load older records')}
            </button>
          </div>
        )}
      </div>

      {/* Audit detail drawer */}
      {detail && (
        <div className="fixed inset-0 bg-slate-900/50 z-50 flex justify-end" onClick={() => setDetail(null)}>
          <div className="bg-white w-full sm:max-w-md h-full overflow-y-auto p-6 shadow-2xl" onClick={(e) => e.stopPropagation()}>
            <div className="flex justify-between items-center mb-4">
              <h3 className="font-bold flex items-center gap-2">
                <FileText className="w-4 h-4 text-teal-700" />
                {lang === 'ar' ? 'تفاصيل السجل' : 'Audit record'}
              </h3>
              <button onClick={() => setDetail(null)}><X className="w-5 h-5" /></button>
            </div>
            <dl className="space-y-3 text-sm">
              <div>
                <dt className="text-[11px] font-bold text-slate-400">{lang === 'ar' ? 'الوقت' : 'Time'}</dt>
                <dd className="font-semibold text-slate-800">{formatDate(detail.created_at, lang, true)}</dd>
              </div>
              <div>
                <dt className="text-[11px] font-bold text-slate-400">{lang === 'ar' ? 'المستخدم' : 'User'}</dt>
                <dd className="font-mono font-bold text-slate-800">{detail.username}</dd>
              </div>
              <div>
                <dt className="text-[11px] font-bold text-slate-400">{lang === 'ar' ? 'الإجراء' : 'Action'}</dt>
                <dd>
                  <span className={`px-2 py-0.5 rounded-full text-xs font-bold ${sevBadge(detail.severity)}`}>{actionLabel(detail.action, ar)}</span>
                  <span className="ms-2 font-mono text-[11px] text-slate-400" dir="ltr">{detail.action}</span>
                </dd>
              </div>
              <div>
                <dt className="text-[11px] font-bold text-slate-400">{lang === 'ar' ? 'الفرع' : 'Branch'}</dt>
                <dd className="font-semibold text-slate-800">{branchName(detail.branch_id)}</dd>
              </div>
              <div>
                <dt className="text-[11px] font-bold text-slate-400">{lang === 'ar' ? 'الخطورة' : 'Severity'}</dt>
                <dd className="font-semibold text-slate-800">{sevLabel(detail.severity)}</dd>
              </div>
              {(detail.entity_type || detail.entity_id) && (
                <div>
                  <dt className="text-[11px] font-bold text-slate-400">{lang === 'ar' ? 'العنصر' : 'Entity'}</dt>
                  <dd className="font-mono text-xs text-slate-700" dir="ltr">{detail.entity_type}{detail.entity_id ? ` #${detail.entity_id}` : ''}</dd>
                </div>
              )}
              {detail.details && (
                <div>
                  <dt className="text-[11px] font-bold text-slate-400">{lang === 'ar' ? 'التفاصيل' : 'Details'}</dt>
                  <dd className="text-slate-700 whitespace-pre-wrap break-words">{detail.details}</dd>
                </div>
              )}
              <div>
                <dt className="text-[11px] font-bold text-slate-400">IP</dt>
                <dd className="font-mono text-xs text-slate-500" dir="ltr">{detail.ip_address}</dd>
              </div>
            </dl>
          </div>
        </div>
      )}
    </div>
  );
};
