import React, { useEffect, useState } from 'react';
import { Activity, Download, RefreshCw } from 'lucide-react';
import { apiRequest, apiDownload } from '@/shared/api/api';
import { getDesktopBridge } from '@/shared/lib/desktop';
import { useApp } from '@/shared/state/AppContext';
import { formatSize, formatNum } from '@/shared/i18n/i18n';
import { AR_DAYS, AR_HOURS, arCountPhrase } from '@/shared/i18n/arabicCount';

export interface SystemStatus {
  generated_at: string;
  database: { engine: string; size_mb: number | null };
  last_backup: {
    filename: string | null;
    created_at: string | null;
    age_hours: number | null;
    count: number;
    /** Whether this machine could restore the newest copy. null: taken before the version was recorded. */
    restorable?: boolean | null;
    dump_version?: string | null;
    restore_version?: string | null;
  };
  errors: { server_errors_24h: number; failed_logins_24h: number };
  migrations: { state: 'up_to_date' | 'pending' | 'not_tracked' | 'newer_database'; current: string | null; head: string | null; pending: string[] };
  log_format: string;
}

type Tone = 'ok' | 'warn' | 'bad' | 'neutral';
const TONE: Record<Tone, string> = {
  ok: 'bg-emerald-50 border-emerald-200 text-emerald-800',
  warn: 'bg-amber-50 border-amber-200 text-amber-800',
  bad: 'bg-rose-50 border-rose-200 text-rose-800',
  neutral: 'bg-slate-50 border-slate-200 text-slate-700',
};

export function backupTone(s: SystemStatus['last_backup']): Tone {
  if (s.age_hours === null) return 'bad';
  if (s.age_hours > 24 * 7) return 'bad';
  if (s.age_hours > 48) return 'warn';
  return 'ok';
}

export function backupAgeText(hours: number | null, ar: boolean): string {
  if (hours === null) return ar ? 'لا توجد نسخة احتياطية لحد دلوقتي' : 'No backup yet';
  if (hours < 1) return ar ? 'من أقل من ساعة' : 'less than an hour ago';
  if (hours < 48) {
    const h = Math.round(hours);
    return ar ? `من ${arCountPhrase(h, AR_HOURS, (n) => formatNum(n, 'ar'))}` : `${h} h ago`;
  }
  const d = Math.round(hours / 24);
  return ar ? `من ${arCountPhrase(d, AR_DAYS, (n) => formatNum(n, 'ar'))}` : `${d} days ago`;
}

export default function SystemHealthPanel({ refreshKey = 0 }: { refreshKey?: number }) {
  const { lang } = useApp();
  const ar = lang === 'ar';
  const [data, setData] = useState<SystemStatus | null>(null);
  const [failed, setFailed] = useState(false);
  const [loading, setLoading] = useState(false);
  const [diagBusy, setDiagBusy] = useState(false);
  const [diagFailed, setDiagFailed] = useState(false);

  const load = async () => {
    setLoading(true);
    try {
      setData(await apiRequest<SystemStatus>('/api/admin/system-status'));
      setFailed(false);
    } catch {
      setFailed(true);
    } finally {
      setLoading(false);
    }
  };

  const downloadDiagnostics = async () => {
    setDiagBusy(true);
    setDiagFailed(false);
    try {
      const bridge = getDesktopBridge();
      if (bridge?.saveDiagnosticsToDisk) {
        // Desktop: one-click save, then the file manager opens on the saved bundle so the
        // owner can drag it into WhatsApp/email. Browser path stays a plain download.
        const bundle = await apiRequest<Record<string, unknown>>('/api/admin/diagnostics');
        const stamp = new Date().toISOString().slice(0, 19).replace(/[:T]/g, '-');
        const res = await bridge.saveDiagnosticsToDisk(JSON.stringify(bundle, null, 2), `pharmacore-diagnostics-${stamp}.json`);
        if (!res.ok && !res.canceled) throw new Error(res.error || 'save failed');
      } else {
        await apiDownload('/api/admin/diagnostics', 'pharmacore-diagnostics.json');
      }
    } catch {
      setDiagFailed(true);
    } finally {
      setDiagBusy(false);
    }
  };

  useEffect(() => {
    load();
  }, [refreshKey]);

  const mig = data?.migrations;
  const cards: { key: string; title: string; value: string; note: string; tone: Tone }[] = data && mig ? [
    {
      key: 'db',
      title: ar ? 'قاعدة البيانات' : 'Database',
      value: data.database.size_mb === null ? '-' : formatSize(data.database.size_mb * 1024 * 1024, lang),
      note: data.database.engine === 'postgresql' ? 'PostgreSQL' : 'SQLite',
      tone: 'neutral',
    },
    {
      key: 'backup',
      title: ar ? 'آخر نسخة احتياطية' : 'Last backup',
      value: backupAgeText(data.last_backup.age_hours, ar),
      // A snapshot this machine cannot restore is not a healthy backup, however fresh it is: it says so here, on
      // the panel the owner opens when something feels wrong, in the same words as the backups list (#2314).
      note: data.last_backup.restorable === false
        ? (ar
          ? `النسخة دي مش هترجع على السيرفر ده — مكتوبة بـpg_dump ${data.last_backup.dump_version ?? '؟'} والموجود ${data.last_backup.restore_version ?? '؟'}`
          : `This copy will not restore on this server - written by pg_dump ${data.last_backup.dump_version ?? '?'}, this server has ${data.last_backup.restore_version ?? '?'}`)
        : data.last_backup.count > 0
          ? (ar ? `${formatNum(data.last_backup.count, lang)} نسخة محفوظة` : `${formatNum(data.last_backup.count, lang)} saved`)
          : (ar ? 'اضغط "إنشاء نسخة احتياطية الآن"' : 'Use "Create Backup Snapshot Now"'),
      tone: data.last_backup.restorable === false ? 'bad' : backupTone(data.last_backup),
    },
    {
      key: 'errors',
      title: ar ? 'أخطاء السيرفر (٢٤ ساعة)' : 'Server errors (24 h)',
      value: String(data.errors.server_errors_24h),
      note: data.errors.server_errors_24h === 0
        ? (ar ? 'لا توجد أخطاء' : 'No errors')
        : (ar ? 'راجع سجل السيرفر بالـ request id' : 'Check the server log by request id'),
      tone: data.errors.server_errors_24h === 0 ? 'ok' : 'warn',
    },
    {
      key: 'logins',
      title: ar ? 'محاولات دخول فاشلة (٢٤ ساعة)' : 'Failed logins (24 h)',
      value: String(data.errors.failed_logins_24h),
      note: ar ? 'من سجل التدقيق' : 'From the audit trail',
      tone: data.errors.failed_logins_24h >= 20 ? 'warn' : 'neutral',
    },
    {
      key: 'migrations',
      title: ar ? 'تحديثات قاعدة البيانات' : 'Database migrations',
      value: mig.state === 'up_to_date'
        ? (ar ? 'محدّثة' : 'Up to date')
        : mig.state === 'pending'
          ? (ar ? `${formatNum(mig.pending.length, lang)} تحديث مستني` : `${formatNum(mig.pending.length, lang)} pending`)
          : mig.state === 'newer_database'
            ? (ar ? 'أحدث من النسخة دي' : 'Newer than this app')
            : (ar ? 'غير متتبّعة' : 'Not tracked'),
      note: mig.state === 'pending'
        ? (ar ? 'شغّل alembic upgrade head بعد نسخة احتياطية' : 'Run alembic upgrade head after a backup')
        : mig.state === 'newer_database'
          ? (ar ? 'القاعدة اتحدّثت بنسخة أحدث. ثبّت النسخة الأحدث تاني أو استرجع نسخة احتياطية قبل التحديث' : 'The database was migrated by a newer version. Install that version again or restore a backup from before the update')
          : mig.state === 'not_tracked'
          ? (ar ? 'القاعدة اتعملت من التطبيق مباشرة' : 'Database was created by the app itself')
          : (mig.current ?? ''),
      tone: mig.state === 'pending' || mig.state === 'newer_database' ? 'warn' : mig.state === 'up_to_date' ? 'ok' : 'neutral',
    },
    {
      key: 'logs',
      title: ar ? 'شكل سجل السيرفر' : 'Server log format',
      value: data.log_format === 'json' ? 'JSON' : (ar ? 'نص عادي' : 'Plain text'),
      note: ar ? 'سجل نصي قياسي لتسهيل المراجعة والدعم الفني' : 'Standard readable log format for support & diagnostics',
      tone: 'neutral',
    },
  ] : [];

  return (
    <div className="bg-white rounded-2xl border border-slate-200 p-5" data-testid="system-health">
      <div className="flex items-center justify-between gap-2 mb-3">
        <h4 className="font-bold text-sm text-slate-900 flex items-center gap-2">
          <Activity className="w-4 h-4 text-teal-700" />
          {ar ? 'صحة النظام' : 'System Health'}
        </h4>
        <div className="flex items-center gap-2">
        <button
          type="button"
          data-testid="diagnostics-download"
          onClick={downloadDiagnostics}
          disabled={diagBusy}
          title={ar ? 'ملف واحد للدعم الفني: إصدارات، إعدادات من غير أسرار، آخر أخطاء. من غير أي بيانات عملاء أو مبيعات.' : 'One file for support: versions, config without secrets, recent errors. No customer or sales data.'}
          className="inline-flex items-center gap-1 px-2.5 py-1.5 min-h-10 rounded-lg bg-white border border-slate-200 text-[11px] font-bold text-slate-700 cursor-pointer disabled:opacity-50"
        >
          <Download className="w-3.5 h-3.5" /> {ar ? 'تنزيل ملف التشخيص' : 'Download diagnostics'}
        </button>
        <button
          onClick={load}
          disabled={loading}
          className="inline-flex items-center gap-1 px-2.5 py-1.5 min-h-10 rounded-lg bg-white border border-slate-200 text-[11px] font-bold text-slate-700 cursor-pointer disabled:opacity-50"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} /> {ar ? 'تحديث' : 'Refresh'}
        </button>
        </div>
      </div>
      {diagFailed && <p role="alert" className="text-xs text-rose-700 mb-2">{ar ? 'ماقدرناش ننزل ملف التشخيص. جرّب تاني.' : 'Could not download the diagnostics file. Try again.'}</p>}
      {failed && !data && (
        <p className="text-xs text-rose-700">{ar ? 'ماقدرناش نجيب حالة النظام. جرّب تاني.' : 'Could not load system status. Try again.'}</p>
      )}
      {!data && !failed && <p className="text-xs text-slate-400">{ar ? 'جارٍ التحميل...' : 'Loading...'}</p>}
      {data && (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
          {cards.map((c) => (
            <div key={c.key} data-testid={`health-${c.key}`} className={`rounded-xl border p-3 ${TONE[c.tone]}`}>
              <div className="text-[11px] font-bold opacity-80">{c.title}</div>
              <div className="text-lg font-black mt-0.5">{c.key === 'db' ? <span dir="ltr">{c.value}</span> : c.value}</div>
              {/* the row's direction follows the interface language, never the container: an English sentence
                  inside an RTL box lays its fragments out backwards and reads as the opposite claim (#2314) */}
              <div dir={ar ? 'rtl' : 'ltr'} className="text-[11px] opacity-80 mt-0.5">{c.note}</div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
