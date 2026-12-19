import React, { useEffect, useState } from 'react';
import { printPage } from '@/shared/lib/print';
import { Printer, TrendingUp, TrendingDown, Wallet, PackageX, CalendarClock, Stamp, Banknote } from 'lucide-react';
import { apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { formatDate, formatEGP, formatNum, formatPct } from '@/shared/i18n/i18n';
import { AR_DAYS, AR_INVOICES, AR_SHIFTS_CLOSED, arCountPhrase } from '@/shared/i18n/arabicCount';
import { SkeletonList } from '@/shared/ui/Skeleton';
import { LoadError } from '@/shared/ui/LoadError';

interface Digest {
  period: string;
  date_from: string;
  date_to: string;
  sales: { revenue: number; invoices: number; avg_ticket: number };
  prev_sales: { revenue: number; invoices: number; avg_ticket: number };
  vs_prev_pct: number | null;
  drawer_variance: { closed_shifts: number; net_difference: number; shifts_with_difference: number; worst_difference: number };
  low_stock_count: number;
  expiry: { expiring_soon: number; expired: number; near_days: number };
  pending_approvals: { count: number; total_amount: number };
}

export const OwnerDigestPage: React.FC = () => {
  const { lang, pick, branches } = useApp();
  const [period, setPeriod] = useState<'daily' | 'weekly'>('daily');
  const [branchId, setBranchId] = useState('');
  const [data, setData] = useState<Digest | null>(null);
  const [loading, setLoading] = useState(true);
  const ar = lang === 'ar';

  const [tick, setTick] = useState(0);
  useEffect(() => {
    setLoading(true);
    const qs = `?period=${period}${branchId ? `&branch_id=${branchId}` : ''}`;
    // a newer period/branch (or leaving the screen) cancels this request, so a slow older answer cannot replace newer data
    const ctl = new AbortController();
    apiRequest<Digest>(`/api/kpi/owner-digest${qs}`, { signal: ctl.signal })
      .then(setData)
      .catch((e: any) => { if (e?.name !== 'AbortError') setData(null); })
      .finally(() => { if (!ctl.signal.aborted) setLoading(false); });
    return () => ctl.abort();
  }, [period, branchId, tick]);

  const Stat = ({ icon: Icon, title, value, sub, tone }: { icon: any; title: string; value: string; sub?: string; tone?: string }) => (
    <div className={`rounded-2xl border p-4 ${tone || 'border-slate-200 bg-white'}`}>
      <div className="flex items-center gap-2 text-xs font-bold text-slate-500 mb-1.5">
        <Icon className="w-4 h-4 text-teal-700" />
        {title}
      </div>
      <div className="text-xl font-extrabold text-slate-900">{value}</div>
      {sub && <div className="text-[11px] text-slate-500 mt-1">{sub}</div>}
    </div>
  );

  return (
    <div className="space-y-5 max-w-4xl">
      <div className="flex flex-wrap items-center gap-2 no-print">
        <div className="inline-flex rounded-xl bg-white border border-slate-200 p-1">
          {(['daily', 'weekly'] as const).map((p) => (
            <button
              key={p}
              onClick={() => setPeriod(p)}
              aria-pressed={period === p}
              className={`px-3.5 py-1.5 min-h-10 rounded-lg text-xs font-bold cursor-pointer ${period === p ? 'bg-teal-700 text-white' : 'text-slate-600'}`}
            >
              {p === 'daily' ? (ar ? 'يومي' : 'Daily') : (ar ? 'أسبوعي' : 'Weekly')}
            </button>
          ))}
        </div>
        {branches.length > 1 && (
        <select
          value={branchId}
          onChange={(e) => setBranchId(e.target.value)}
          className="px-3 py-2 rounded-xl border border-slate-200 bg-white text-xs font-bold"
          aria-label={ar ? 'الفرع' : 'Branch'}
        >
          <option value="">{ar ? 'كل الفروع' : 'All branches'}</option>
          {branches.map((b) => (
            <option key={b.id} value={b.id}>{pick(b.name_en, b.name_ar)}</option>
          ))}
        </select>
        )}
        <button
          onClick={() => printPage(lang)}
          className="inline-flex items-center gap-1.5 px-3.5 py-2 min-h-10 rounded-xl border border-slate-200 bg-white hover:bg-slate-50 text-xs font-bold cursor-pointer"
        >
          <Printer className="w-4 h-4 text-teal-700" />
          {ar ? 'طباعة' : 'Print'}
        </button>
      </div>

      {loading && <SkeletonList label={ar ? 'جاري تحميل الملخص' : 'Loading digest'} />}

      {!loading && !data && (
        <LoadError onRetry={() => setTick((t) => t + 1)} label={ar ? 'تعذر تحميل الملخص. جرّب تاني.' : 'Could not load the digest. Try again.'} />
      )}

      {!loading && data && (
        <div className="print-area document-sheet space-y-4">
          <div className="text-xs text-slate-500">
            {ar
              ? `ملخص ${period === 'daily' ? 'يوم' : 'أسبوع'} ${formatDate(data.date_from, lang)}${data.date_from !== data.date_to ? ` إلى ${formatDate(data.date_to, lang)}` : ''}`
              : `${period === 'daily' ? 'Day' : 'Week'} digest ${formatDate(data.date_from, lang)}${data.date_from !== data.date_to ? ` to ${formatDate(data.date_to, lang)}` : ''}`}
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div className="rounded-2xl border border-teal-200 bg-teal-50/60 p-4 sm:col-span-2">
              <div className="flex items-center gap-2 text-xs font-bold text-slate-500 mb-1.5">
                <Banknote className="w-4 h-4 text-teal-700" />
                {ar ? 'المبيعات' : 'Sales'}
              </div>
              <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1">
                <div className="text-2xl font-extrabold text-slate-900">{formatEGP(data.sales.revenue, lang)}</div>
                {data.vs_prev_pct !== null && (
                  <span className={`inline-flex items-center gap-1 text-xs font-bold ${data.vs_prev_pct >= 0 ? 'text-emerald-700' : 'text-rose-700'}`}>
                    {data.vs_prev_pct >= 0 ? <TrendingUp className="w-3.5 h-3.5" /> : <TrendingDown className="w-3.5 h-3.5" />}
                    {formatPct(data.vs_prev_pct, lang, true)}
                    {ar ? (period === 'daily' ? ' عن إمبارح' : ' عن الأسبوع اللي فات') : (period === 'daily' ? ' vs yesterday' : ' vs last week')}
                  </span>
                )}
              </div>
              <div className="text-[11px] text-slate-500 mt-1">
                {ar
                  ? `${arCountPhrase(data.sales.invoices, AR_INVOICES, (n) => formatNum(n, lang))} • متوسط الفاتورة ${formatEGP(data.sales.avg_ticket, lang)}`
                  : `${formatNum(data.sales.invoices, lang)} invoices • avg ticket ${formatEGP(data.sales.avg_ticket, lang)}`}
              </div>
            </div>

            <Stat
              icon={Wallet}
              title={ar ? 'فرق الدرج' : 'Drawer variance'}
              value={formatEGP(data.drawer_variance.net_difference, lang)}
              sub={ar
                ? `${arCountPhrase(data.drawer_variance.closed_shifts, AR_SHIFTS_CLOSED, (n) => formatNum(n, lang))} • ${formatNum(data.drawer_variance.shifts_with_difference, lang)} فيهم فرق`
                : `${formatNum(data.drawer_variance.closed_shifts, lang)} closed shifts • ${formatNum(data.drawer_variance.shifts_with_difference, lang)} with a difference`}
              tone={Math.abs(data.drawer_variance.net_difference) >= 0.01 ? 'border-amber-200 bg-amber-50/60' : undefined}
            />
            <Stat
              icon={PackageX}
              title={ar ? 'النواقص' : 'Low stock'}
              value={formatNum(data.low_stock_count, lang)}
              sub={ar ? 'صنف عند الحد الأدنى أو أقل' : 'medicines at or below minimum'}
              tone={data.low_stock_count > 0 ? 'border-amber-200 bg-amber-50/60' : undefined}
            />
            <Stat
              icon={CalendarClock}
              title={ar ? 'الصلاحية' : 'Expiry'}
              value={formatNum(data.expiry.expiring_soon, lang)}
              sub={ar
                ? `تشغيلة تنتهي خلال ${arCountPhrase(data.expiry.near_days, AR_DAYS, (n) => formatNum(n, lang))}${data.expiry.expired > 0 ? ` • ${formatNum(data.expiry.expired, lang)} منتهية` : ''}`
                : `batches expire within ${formatNum(data.expiry.near_days, lang)} days${data.expiry.expired > 0 ? ` • ${formatNum(data.expiry.expired, lang)} expired` : ''}`}
              tone={data.expiry.expired > 0 ? 'border-rose-200 bg-rose-50/60' : data.expiry.expiring_soon > 0 ? 'border-amber-200 bg-amber-50/60' : undefined}
            />
            <Stat
              icon={Stamp}
              title={ar ? 'موافقات معلقة' : 'Pending approvals'}
              value={formatNum(data.pending_approvals.count, lang)}
              sub={ar
                ? `طلبات سحب درج بانتظار موافقتك${data.pending_approvals.count > 0 ? ` • ${formatEGP(data.pending_approvals.total_amount, lang)}` : ''}`
                : `drawer cash-out requests waiting${data.pending_approvals.count > 0 ? ` • ${formatEGP(data.pending_approvals.total_amount, lang)}` : ''}`}
              tone={data.pending_approvals.count > 0 ? 'border-amber-200 bg-amber-50/60' : undefined}
            />
          </div>
        </div>
      )}
    </div>
  );
};
