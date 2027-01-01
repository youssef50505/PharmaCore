import React, { useEffect, useMemo, useRef, useState } from 'react';
import { ShieldCheck, DatabaseBackup, Download, RotateCcw, FileText, FileDown, FileSpreadsheet, X, Archive, BadgeCheck } from 'lucide-react';
import { apiDownload, apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { backupFailureText } from '@/modules/platform/backupFailureText';
import { useSubmitGuard } from '@/shared/hooks/useSubmitGuard';
import { formatSize, formatDate, formatNum } from '@/shared/i18n/i18n';
import SystemHealthPanel from '@/modules/platform/components/SystemHealthPanel';
import { FirstDayChecklist } from '@/modules/dashboard/components/FirstDayChecklist';
import { DateField } from '@/shared/ui/DateField';

/**
 * A saved snapshot. `restorable` is the server's answer to "can this machine restore this file": true, false, or
 * null when the file predates the version record - and null is shown as unknown, never as a promise (#2314).
 */
type BackupRow = {
  filename: string;
  size_kb: number;
  created_at: string;
  restorable?: boolean | null;
  dump_version?: string | null;
  restore_version?: string | null;
};

/** What the server says about a restore that started and never finished: the safety copy to go back to. */
type RestoreIncomplete = { safety_backup: string; snapshot?: string | null; started_at?: string | null };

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
  MEDICINE_VAT_TREATMENT_SET: { en: 'VAT treatment set', ar: 'تصنيف ضريبي' },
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
  DATABASE_BACKUP_UNRESTORABLE: { en: 'Backup taken that this server cannot restore', ar: 'نسخة اتعملت والسيرفر مش قادر يسترجعها' },
  BACKUP_DOWNLOADED: { en: 'Backup downloaded', ar: 'تنزيل نسخة احتياطية' },
  STOCK_TRANSFER: { en: 'Stock transfer', ar: 'تحويل مخزون' },
  ACCESS_DENIED: { en: 'Access refused', ar: 'محاولة دخول مرفوضة' },
  USER_DEACTIVATED: { en: 'Employee deactivated', ar: 'إيقاف موظف' },
  USER_REACTIVATED: { en: 'Employee reactivated', ar: 'إعادة تفعيل موظف' },
  USER_BRANCH_CHANGED: { en: 'Employee moved branch', ar: 'نقل موظف لفرع آخر' },
  SYSTEM_INITIALIZED: { en: 'System initialized', ar: 'تهيئة النظام' },
  MEDICINES_IMPORTED: { en: 'Medicines imported', ar: 'استيراد أدوية' },
  CATALOG_IMPORTED: { en: 'Catalog imported', ar: 'استيراد كتالوج' },
  CUSTOMERS_IMPORTED: { en: 'Customers imported', ar: 'استيراد عملاء' },
  CUSTOMERS_IMPORT_UNDONE: { en: 'Customer import undone', ar: 'إلغاء استيراد عملاء' },
  OPENING_STOCK_IMPORTED: { en: 'Opening stock imported', ar: 'استيراد رصيد افتتاحي' },
  OPENING_BALANCES_SET: { en: 'Opening balances set', ar: 'تسجيل أرصدة افتتاحية' },
  OPENING_PARTY_BALANCES_SET: { en: 'Opening customer and supplier balances', ar: 'أرصدة افتتاحية للعملاء والموردين' },
  OPENING_PARTY_BALANCE_CORRECTED: { en: 'Opening balance corrected', ar: 'تصحيح رصيد افتتاحي' },
  SCHEDULED_BACKUP: { en: 'Scheduled backup', ar: 'نسخة احتياطية مجدولة' },
  BACKUP_DRY_RUN: { en: 'Backup checked', ar: 'فحص نسخة احتياطية' },
  BACKUP_DRY_RUN_FAILED: { en: 'Backup check failed', ar: 'فحص نسخة احتياطية فشل' },
  AUDIT_LOG_EXPORTED: { en: 'Audit log exported', ar: 'تصدير سجل التدقيق' },
  DIAGNOSTICS_DOWNLOADED: { en: 'Diagnostics downloaded', ar: 'تنزيل تشخيصات' },
  DEMO_DATA_RESET: { en: 'Demo data reset', ar: 'إعادة تعيين بيانات العرض' },
  MEDICINE_CREATED: { en: 'Medicine added', ar: 'إضافة دواء' },
  MEDICINE_UPDATED: { en: 'Medicine updated', ar: 'تعديل دواء' },
  MEDICINE_DEACTIVATED: { en: 'Medicine deactivated', ar: 'إيقاف دواء' },
  MEDICINE_IMAGE_SET: { en: 'Medicine image set', ar: 'تعيين صورة دواء' },
  MEDICINE_IMAGE_REMOVED: { en: 'Medicine image removed', ar: 'حذف صورة دواء' },
  BATCH_ADDED: { en: 'Batch added', ar: 'إضافة تشغيلة' },
  BATCH_RECALL_OPENED: { en: 'Batch recall opened', ar: 'فتح استدعاء تشغيلة' },
  BATCH_RECALL_CLOSED: { en: 'Batch recall closed', ar: 'قفل استدعاء تشغيلة' },
  CONTROLLED_CLASS_CHANGED: { en: 'Controlled class changed', ar: 'تغيير تصنيف دواء مراقب' },
  CONTROLLED_DISPENSED: { en: 'Controlled medicine dispensed', ar: 'صرف دواء مراقب' },
  CONTROLLED_REGISTER_EXPORTED: { en: 'Controlled register exported', ar: 'تصدير سجل المراقبات' },
  REGISTER_CREATED: { en: 'Controlled register created', ar: 'إنشاء سجل مراقب' },
  CLINICAL_ALERT_ACK: { en: 'Clinical alert acknowledged', ar: 'إقرار تنبيه سريري' },
  STOCKTAKE_APPLIED: { en: 'Stocktake applied', ar: 'تنفيذ جرد' },
  STOCK_COUNT_OPENED: { en: 'Stock count opened', ar: 'فتح جرد' },
  STOCK_COUNT_SENT_FOR_APPROVAL: { en: 'Stock count sent for approval', ar: 'إرسال جرد للاعتماد' },
  STOCK_COUNT_APPROVED: { en: 'Stock count approved', ar: 'اعتماد جرد' },
  STOCK_COUNT_REJECTED: { en: 'Stock count rejected', ar: 'رفض جرد' },
  STOCK_COUNT_CANCELLED: { en: 'Stock count cancelled', ar: 'إلغاء جرد' },
  STOCK_TRANSFER_SHIPPED: { en: 'Transfer shipped', ar: 'تحويل مخزون (إرسال)' },
  STOCK_TRANSFER_RECEIVED: { en: 'Transfer received', ar: 'تحويل مخزون (استلام)' },
  STOCK_TRANSFER_CANCELLED: { en: 'Transfer cancelled', ar: 'إلغاء تحويل مخزون' },
  CUSTOMER_CREATED: { en: 'Customer added', ar: 'إضافة عميل' },
  CUSTOMER_UPDATED: { en: 'Customer updated', ar: 'تعديل عميل' },
  CUSTOMER_DELETED: { en: 'Customer deleted', ar: 'حذف عميل' },
  CUSTOMER_DEACTIVATED: { en: 'Customer deactivated', ar: 'إيقاف عميل' },
  CUSTOMER_DEBT_PAYMENT: { en: 'Customer debt payment', ar: 'سداد مديونية عميل' },
  CUSTOMER_DEBT_WRITTEN_OFF: { en: 'Debt written off', ar: 'إعدام مديونية' },
  SUPPLIER_CREATED: { en: 'Supplier added', ar: 'إضافة مورد' },
  SUPPLIER_UPDATED: { en: 'Supplier updated', ar: 'تعديل مورد' },
  SUPPLIER_DEACTIVATED: { en: 'Supplier deactivated', ar: 'إيقاف مورد' },
  SUPPLIER_REACTIVATED: { en: 'Supplier reactivated', ar: 'إعادة تفعيل مورد' },
  SUPPLIER_PRICES_SAVED: { en: 'Supplier prices saved', ar: 'حفظ أسعار مورد' },
  SUPPLIER_PRICE_DELETED: { en: 'Supplier price deleted', ar: 'حذف سعر مورد' },
  PO_APPROVED: { en: 'Purchase order approved', ar: 'اعتماد أمر شراء' },
  PO_CANCELLED: { en: 'Purchase order cancelled', ar: 'إلغاء أمر شراء' },
  SHIFT_CASH_OUT: { en: 'Drawer cash-out', ar: 'مصروف من الدرج' },
  SHIFT_CASH_OUT_REQUESTED: { en: 'Cash-out requested', ar: 'طلب مصروف من الدرج' },
  SHIFT_CASH_OUT_APPROVED: { en: 'Cash-out approved', ar: 'اعتماد مصروف من الدرج' },
  SHIFT_CASH_OUT_REFUSED: { en: 'Cash-out refused', ar: 'رفض مصروف من الدرج' },
  SHIFT_CASH_OUT_REJECTED: { en: 'Cash-out rejected', ar: 'رفض مصروف من الدرج' },
  SHIFT_CASH_OUT_VOIDED: { en: 'Cash-out voided', ar: 'إلغاء مصروف من الدرج' },
  SHIFT_CASH_OUT_REQUEST_CANCELLED: { en: 'Cash-out request cancelled', ar: 'إلغاء طلب مصروف' },
  SHIFT_CASH_OUT_REQUEST_EXPIRED: { en: 'Cash-out request expired', ar: 'انتهاء طلب مصروف' },
  SHIFT_CLOSE_REFUSED: { en: 'Shift close refused', ar: 'قفل شفت مرفوض' },
  SESSION_CORRECTED: { en: 'Session corrected', ar: 'تصحيح جلسة' },
  SESSION_UNLOCK_DENIED: { en: 'Session unlock refused', ar: 'فتح قفل جلسة مرفوض' },
  SESSION_USER_MISMATCH: { en: 'Different user on this device', ar: 'مستخدم مختلف على الجهاز' },
  USER_ROLE_CHANGED: { en: 'Employee role changed', ar: 'تغيير دور موظف' },
  USER_SALARY_CHANGED: { en: 'Salary changed', ar: 'تغيير راتب' },
  USER_ALLOWANCE_CHANGED: { en: 'Allowance changed', ar: 'تغيير بدلات' },
  ATTENDANCE_CHECKED_OUT: { en: 'Checked out', ar: 'تسجيل انصراف' },
  ADVANCE_CREATED: { en: 'Advance', ar: 'سلفة' },
  ADVANCE_CANCELLED: { en: 'Advance cancelled', ar: 'إلغاء سلفة' },
  ADVANCE_INSTALLMENT_SKIPPED: { en: 'Advance installment skipped', ar: 'تخطي قسط سلفة' },
  ADVANCE_MONTH_SETTLED: { en: 'Advance month settled', ar: 'تسوية سلفة شهر' },
  PAYROLL_RUN: { en: 'Payroll run', ar: 'تشغيل مرتبات' },
  PAYROLL_MONTH_LOCKED: { en: 'Payroll month locked', ar: 'قفل شهر مرتبات' },
  PAYROLL_MONTH_UNLOCKED: { en: 'Payroll month unlocked', ar: 'فتح شهر مرتبات' },
  PAYROLL_BONUS_SET: { en: 'Bonus set', ar: 'تحديد حافز' },
  LEAVE_CREATED: { en: 'Leave added', ar: 'إضافة إجازة' },
  LEAVE_DELETED: { en: 'Leave deleted', ar: 'حذف إجازة' },
  ROTA_CREATED: { en: 'Rota created', ar: 'إنشاء جدول ورديات' },
  ROTA_UPDATED: { en: 'Rota updated', ar: 'تعديل جدول ورديات' },
  ROTA_DELETED: { en: 'Rota deleted', ar: 'حذف جدول ورديات' },
  ROTA_COPIED: { en: 'Rota copied', ar: 'نسخ جدول ورديات' },
  ROTA_SYNC_WEEKLY_OFF: { en: 'Weekly-off synced', ar: 'مزامنة الراحة الأسبوعية' },
  BRANCH_UPDATED: { en: 'Branch updated', ar: 'تعديل فرع' },
  BRANCH_DELETED: { en: 'Branch deleted', ar: 'حذف فرع' },
  PERIOD_CLOSED: { en: 'Period closed', ar: 'قفل فترة' },
  PERIOD_REOPENED: { en: 'Period reopened', ar: 'إعادة فتح فترة' },
  DELIVERY_REMITTED: { en: 'Delivery collection remitted', ar: 'توريد تحصيل الدليفري' },
  DELIVERY_SHORTFALL: { en: 'Delivery collection shortfall', ar: 'عجز في تحصيل الدليفري' },
  HELD_INVOICE_HELD: { en: 'Invoice held', ar: 'تعليق فاتورة' },
  HELD_INVOICE_RESUMED: { en: 'Invoice resumed', ar: 'استئناف فاتورة' },
  HELD_INVOICE_DISCARDED: { en: 'Held invoice discarded', ar: 'إلغاء فاتورة معلقة' },
  HELD_INVOICE_EXPIRED: { en: 'Held invoice expired', ar: 'انتهاء فاتورة معلقة' },
  RETURN_APPROVAL_REQUESTED: { en: 'Return approval requested', ar: 'طلب اعتماد مرتجع' },
  RETURN_APPROVAL_APPROVED: { en: 'Return approved', ar: 'اعتماد مرتجع' },
  RETURN_APPROVAL_REJECTED: { en: 'Return rejected', ar: 'رفض مرتجع' },
  RETURN_APPROVAL_BLOCKED: { en: 'Return blocked', ar: 'مرتجع موقوف' },
  RETURN_APPROVED_BY_OWNER: { en: 'Return approved by owner', ar: 'اعتماد المالك لمرتجع' },
  INSURANCE_COMPANY_CREATED: { en: 'Insurance company added', ar: 'إضافة شركة تأمين' },
  INSURANCE_COMPANY_UPDATED: { en: 'Insurance company updated', ar: 'تعديل شركة تأمين' },
  POLICY_CREATED: { en: 'Insurance policy created', ar: 'إنشاء بوليصة تأمين' },
  POLICY_UPDATED: { en: 'Insurance policy updated', ar: 'تعديل بوليصة تأمين' },
  CLAIM_SETTLED: { en: 'Insurance claim settled', ar: 'تسوية مطالبة تأمين' },
  STATUTORY_SETTLEMENT: { en: 'Statutory settlement', ar: 'تسوية قانونية' },
  DRIVER_CREATED: { en: 'Driver added', ar: 'إضافة سائق' },
  DRIVER_UPDATED: { en: 'Driver updated', ar: 'تعديل سائق' },
  PIN_CHANGE_FAILED: { en: 'PIN change failed', ar: 'محاولة تغيير PIN فاشلة' },
  PIN_RESET: { en: 'PIN reset', ar: 'إعادة تعيين PIN' },
  LICENSE_ACTIVATED: { en: 'License activated', ar: 'تفعيل الترخيص' },
  SETUP_COMPLETED: { en: 'Setup completed', ar: 'إكمال التهيئة' },
  SERVER_ERROR: { en: 'Server error', ar: 'خطأ في السيرفر' },
};
const actionLabel = (action: string, ar: boolean) => {
  const hit = ACTION_LABELS[action];
  if (hit) return ar ? hit.ar : hit.en;
  // An action code with no label must never reach the operator as SHOUTING_SNAKE_CASE. Read it as words; a code
  // that still shows up in English is a missing row in the table above, not a broken screen.
  const words = action.replace(/_+/g, ' ').trim().toLowerCase();
  return words ? words.charAt(0).toUpperCase() + words.slice(1) : action;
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
  const [backups, setBackups] = useState<BackupRow[]>([]);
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
        apiRequest<BackupRow[]>('/api/security/backups'),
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

  useEffect(() => {
    loadRestoreState();
  }, []);

  const knownActions = useMemo(() => {
    const seen = new Set<string>();
    logs.forEach((l) => seen.add(l.action));
    Object.keys(ACTION_LABELS).forEach((a) => seen.add(a));
    return [...seen].sort();
  }, [logs]);

  const createBackup = async (allowUnrestorable = false): Promise<void> => {
    let retryWithOverride = false;
    await guard(async () => {
      try {
        const res = await apiRequest<BackupRow>(
          `/api/security/backup${allowUnrestorable ? '?allow_unrestorable=true' : ''}`, { method: 'POST' });
        notify(res.restorable === false
          ? (lang === 'ar'
            ? `اتعملت النسخة \u2066${res.filename}\u2069 لكن السيرفر مش قادر يسترجعها (مكتوبة بـ\u2066pg_dump ${res.dump_version ?? '؟'}\u2069).`
            : `Backup ${res.filename} written, but this server cannot restore it (written by pg_dump ${res.dump_version ?? '?'}).`)
          : (lang === 'ar'
            ? `تم إنشاء نسخة احتياطية: \u2066${res.filename}\u2069 (${formatSize(res.size_kb * 1024, lang)})`
            : `Database backup created: ${res.filename} (${formatSize(res.size_kb * 1024, lang)})`),
          res.restorable === false ? 'error' : 'info');
        load();
      } catch (err: any) {
        if (err?.code === 'backup_unrestorable') {
          // The server refuses a snapshot it could not restore. Taking it anyway is the owner's call, and it is
          // written to the audit trail with who, when and both versions - so it is asked, never assumed (#2314).
          // The refusal's own fields ride inside the envelope (`err.detail`), and they are the SERVER's pair: nothing
          // was written, so nothing here may read as a file's recorded version. Read through the envelope - at the top
          // level of the error they were always undefined, which printed "pg_restore ?" on the one dialog that exists
          // to name the two versions.
          const refusal = err?.detail || {};
          const dump = refusal.pg_dump_version ?? err?.pg_dump_version ?? '?';
          const client = refusal.pg_restore_version ?? err?.pg_restore_version ?? '?';
          retryWithOverride = window.confirm(lang === 'ar'
            ? `السيرفر عنده pg_restore ${client} والنسخة دي هتتكتب بـpg_dump ${dump}، يعني مش هتقدر تسترجعها من هنا.\n\nآخدها برضه؟ هتتسجل في سجل النشاط باسمك، وهتظهر في القايمة إنها مش قابلة للاسترجاع.`
            : `This server has pg_restore ${client} and would write the snapshot with pg_dump ${dump}, so it could not restore it here.\n\nTake it anyway? It is recorded in the audit trail under your name and listed as not restorable.`);
          return;
        }
        notify(backupFailureText(err, lang, 'create'), 'error');
      }
    });
    // Outside the guard on purpose: the guard drops any call made while another action is still running, so the
    // retry has to wait until the first one has settled or it would silently do nothing.
    if (retryWithOverride) await createBackup(true);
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

  // An unfinished restore leaves the database possibly missing constraints, so it is read on every visit and shown
  // before anything else on the page - not as a toast that can be missed.
  const [restoreIncomplete, setRestoreIncomplete] = useState<RestoreIncomplete | null>(null);
  const [copiedSafety, setCopiedSafety] = useState(false);
  const loadRestoreState = async () => {
    try {
      const res = await apiRequest<RestoreIncomplete | null>('/api/security/restore-incomplete');
      setRestoreIncomplete(res && res.safety_backup ? res : null);
    } catch {
      // An older server without this route must not break the page; there is simply nothing to warn about.
      setRestoreIncomplete(null);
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
        notify(backupFailureText(err, lang, 'check'), 'error');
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
        notify(backupFailureText(err, lang, 'restore'), 'error');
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
      {restoreIncomplete && (
        <div
          role="alert"
          data-testid="restore-incomplete-banner"
          className="bg-rose-50 border-2 border-rose-300 rounded-2xl p-4 flex flex-wrap items-start gap-3"
        >
          <div className="w-10 h-10 rounded-2xl bg-rose-100 text-rose-700 flex items-center justify-center shrink-0">
            <DatabaseBackup className="w-5 h-5" />
          </div>
          <div className="min-w-0 flex-1">
            <div className="font-extrabold text-rose-800">
              {lang === 'ar' ? 'آخر استرجاع ماخلصش' : 'The last restore did not finish'}
            </div>
            <p className="text-xs text-rose-800/90 mt-1 leading-relaxed">
              {lang === 'ar'
                ? 'الاسترجاع اتقطع قبل ما يخلص، فقاعدة البيانات ممكن تكون ناقصة قيود، وأي شغل جديد عليها بيزوّد المشكلة. رجّع النسخة الآمنة اللي تحت دي قبل أي شغل تاني، وبعدها بلّغ المالك.'
                : 'The restore was interrupted before it finished, so the database may be missing constraints, and new work on it makes that worse. Restore the safety copy below before anything else, then tell the owner.'}
              {restoreIncomplete.started_at ? (
                <span className="text-rose-700">
                  {' '}
                  {lang === 'ar' ? 'الاسترجاع بدأ في' : 'The restore started at'} {formatDate(restoreIncomplete.started_at, lang, true)}.
                </span>
              ) : null}
            </p>
            <div className="flex flex-wrap items-center gap-2 mt-2">
              <span className="text-[11px] text-rose-700">{lang === 'ar' ? 'النسخة الآمنة:' : 'Safety copy:'}</span>
              <code dir="ltr" className="px-2 py-1 rounded-lg bg-white border border-rose-200 text-[11px] font-mono text-slate-800 break-all">
                {restoreIncomplete.safety_backup}
              </code>
              <button
                type="button"
                onClick={async () => {
                  try {
                    await navigator.clipboard.writeText(restoreIncomplete.safety_backup);
                    setCopiedSafety(true);
                    notify(lang === 'ar' ? 'تم نسخ اسم النسخة الآمنة.' : 'Safety copy name copied.');
                    window.setTimeout(() => setCopiedSafety(false), 2000);
                  } catch {
                    notify(lang === 'ar' ? 'المتصفح منع النسخ. علّم على الاسم وانسخه بإيدك.' : 'The browser blocked the copy. Select the name and copy it by hand.', 'error');
                  }
                }}
                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-rose-700 hover:bg-rose-800 text-white text-[11px] font-bold cursor-pointer"
                data-testid="restore-incomplete-copy"
              >
                <FileText className="w-3.5 h-3.5" />
                {copiedSafety
                  ? (lang === 'ar' ? 'اتنسخ' : 'Copied')
                  : (lang === 'ar' ? 'انسخ الاسم' : 'Copy the name')}
              </button>
            </div>
          </div>
        </div>
      )}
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
            onClick={() => createBackup()}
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
                  <div className="text-slate-400">{formatSize(b.size_kb * 1024, lang)} • {formatDate(b.created_at, lang, true)}</div>
                  <div className="mt-1">
                    {/* Every Latin name and version sits in its own <bdi>: inside an Arabic sentence the bidi
                        algorithm otherwise moves "pg_dump 17.2" to the wrong end and the one line that says the
                        copy cannot be restored reads as noise (#2314). */}
                    {b.restorable === false ? (
                      <span
                        dir={lang === 'ar' ? 'rtl' : 'ltr'}
                        className="inline-flex flex-wrap items-baseline gap-x-1 px-2 py-0.5 rounded-md bg-rose-50 text-rose-700 font-bold"
                      >
                        <span>{lang === 'ar' ? 'قابلة للاسترجاع: لأ —' : 'Restorable: no -'}</span>
                        <span>{lang === 'ar' ? 'مكتوبة بـ' : 'written by'}</span>
                        <bdi className="font-mono">pg_dump {b.dump_version ?? (lang === 'ar' ? '؟' : '?')}</bdi>
                        <span>{lang === 'ar' ? 'والسيرفر عنده' : 'and this server has'}</span>
                        <bdi className="font-mono">{b.restore_version ?? (lang === 'ar' ? '؟' : '?')}</bdi>
                      </span>
                    ) : b.restorable === true ? (
                      <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-emerald-50 text-emerald-700 font-bold">
                        {lang === 'ar' ? 'قابلة للاسترجاع: أيوه' : 'Restorable: yes'}
                      </span>
                    ) : (
                      <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-slate-100 text-slate-600 font-bold">
                        {lang === 'ar' ? 'قابلة للاسترجاع: مش معروف (نسخة أقدم من تسجيل الإصدار)' : 'Restorable: unknown (taken before versions were recorded)'}
                      </span>
                    )}
                  </div>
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
          <select aria-label={lang === 'ar' ? 'نوع النشاط' : 'Activity type'} value={fGroup} onChange={(e) => setFGroup(e.target.value)} className="px-2 py-1.5 rounded-lg border border-slate-200 bg-white">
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
          <select aria-label={lang === 'ar' ? 'الإجراء' : 'Action'} value={fAction} onChange={(e) => setFAction(e.target.value)} className="px-2 py-1.5 rounded-lg border border-slate-200 bg-white max-w-[150px]">
            <option value="">{lang === 'ar' ? 'كل الإجراءات' : 'All actions'}</option>
            {knownActions.map((a) => <option key={a} value={a}>{actionLabel(a, ar)}</option>)}
          </select>
          <select aria-label={lang === 'ar' ? 'درجة الخطورة' : 'Severity'} value={fSeverity} onChange={(e) => setFSeverity(e.target.value)} className="px-2 py-1.5 rounded-lg border border-slate-200 bg-white">
            <option value="">{lang === 'ar' ? 'كل المستويات' : 'All severities'}</option>
            <option value="info">{ar ? 'معلومة' : 'Info'}</option>
            <option value="warning">{ar ? 'تحذير' : 'Warning'}</option>
            <option value="error">{ar ? 'خطأ' : 'Error'}</option>
            <option value="critical">{ar ? 'حرج' : 'Critical'}</option>
          </select>
          {branches.length > 1 && (
          <select aria-label={lang === 'ar' ? 'الفرع' : 'Branch'} value={fBranch} onChange={(e) => setFBranch(e.target.value)} className="px-2 py-1.5 rounded-lg border border-slate-200 bg-white">
            <option value="">{lang === 'ar' ? 'كل الفروع' : 'All branches'}</option>
            {branches.map((b) => <option key={b.id} value={b.id}>{pick(b.name_en, b.name_ar)}</option>)}
          </select>
          )}
          <input aria-label={lang === 'ar' ? 'المستخدم' : 'Username'} value={fUser} onChange={(e) => setFUser(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && load()} placeholder={lang === 'ar' ? 'المستخدم' : 'Username'} className="px-2 py-1.5 rounded-lg border border-slate-200 w-28" />
          <input aria-label={lang === 'ar' ? 'بحث في التفاصيل' : 'Search details'} value={fQ} onChange={(e) => setFQ(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && load()} placeholder={lang === 'ar' ? 'بحث في التفاصيل' : 'Search details'} className="px-2 py-1.5 rounded-lg border border-slate-200 w-36" />
          <DateField value={fFrom} onChange={(v) => setFFrom(v)} className="px-2 py-1.5 rounded-lg border border-slate-200 bg-white" />
          <DateField value={fTo} onChange={(v) => setFTo(v)} className="px-2 py-1.5 rounded-lg border border-slate-200 bg-white" />
          <button onClick={load} className="px-3 py-1.5 rounded-lg bg-teal-700 text-white font-bold cursor-pointer">{lang === 'ar' ? 'بحث' : 'Search'}</button>
        </div>
        {/* A fixed layout with real column widths: the audit trail has to fit the card at 1024. With the natural
            layout the longest details value set the table width and pushed Session/IP off the right edge, so the
            operator had to scroll sideways to see when a row happened and who it came from. Each column now keeps a
            width its content fits in and every value is cut with an ellipsis, full text on hover and in the drawer. */}
        <table className="w-full table-fixed text-xs">
          <thead className="bg-slate-50 text-slate-500 uppercase">
            <tr>
              <th className="px-3 py-2.5 text-start w-[124px]">{lang === 'ar' ? 'الوقت' : 'Time'}</th>
              <th className="px-3 py-2.5 text-start w-[72px]">{lang === 'ar' ? 'المستخدم' : 'User'}</th>
              <th className="px-3 py-2.5 text-start w-[168px]">{lang === 'ar' ? 'الإجراء' : 'Action'}</th>
              <th className="px-3 py-2.5 text-start hidden xl:table-cell w-[150px]">{lang === 'ar' ? 'الفرع' : 'Branch'}</th>
              <th className="px-3 py-2.5 text-start hidden md:table-cell">{lang === 'ar' ? 'التفاصيل' : 'Details'}</th>
              <th className="px-3 py-2.5 text-start hidden md:table-cell w-[116px]">{lang === 'ar' ? 'الجلسة / IP' : 'Session / IP'}</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {logs.map((l) => (
              <tr key={l.id} onClick={() => setDetail(l)} className="hover:bg-slate-50 cursor-pointer">
                <td className="px-3 py-2.5 text-slate-400">
                  {/* date over time, two short lines: a 12px "07/12/2026 04:56" never fits a narrow column in one
                      line, and cutting the year off a timestamp is worse than spending a second line on it. */}
                  <span className="block leading-tight">{formatDate(l.created_at, lang, true)}</span>
                </td>
                <td className="px-3 py-2.5 font-mono font-bold text-slate-700">
                  <span className="block truncate" title={l.username}>{l.username}</span>
                </td>
                <td className="px-3 py-2.5">
                  <span className={`inline-block max-w-full truncate align-middle px-2 py-0.5 rounded-full font-bold ${sevBadge(l.severity)}`} title={actionLabel(l.action, ar)}>
                    {actionLabel(l.action, ar)}
                  </span>
                </td>
                {/* below 1280 the branch column goes away and its width goes to the details: at 1024 every row
                    said the same branch name while the details the operator actually came to read were cut short. */}
                <td className="px-3 py-2.5 text-slate-500 hidden xl:table-cell">
                  <span className="block truncate" title={branchName(l.branch_id)}>{branchName(l.branch_id)}</span>
                </td>
                <td className="px-3 py-2.5 text-slate-600 hidden md:table-cell">
                  {/* Audit details can be a whole import summary. Cut it with an ellipsis and keep the full text on
                      hover (and in the row's drawer) instead of letting one long value widen the table. */}
                  <span className="block truncate" title={`${branchName(l.branch_id)} — ${l.details ?? ''}`}>{l.details}</span>
                </td>
                <td className="px-3 py-2.5 font-mono text-slate-400 hidden md:table-cell">
                  <span className="block truncate" dir="ltr" title={`${l.session_id ? `#${l.session_id} ` : ''}${l.ip_address ?? ''}`}>
                    {l.session_id ? <span className="text-teal-700 font-bold" dir="ltr">#{l.session_id} </span> : null}{l.ip_address}
                  </span>
                </td>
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
