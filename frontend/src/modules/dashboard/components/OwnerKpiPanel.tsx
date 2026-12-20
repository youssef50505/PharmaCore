import React, { useEffect, useState } from 'react';
import { printPage } from '@/shared/lib/print';
import { apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { formatDate, formatDayMonth, formatNum, formatPct } from '@/shared/i18n/i18n';
import { AR_INVOICES, arCountPhrase } from '@/shared/i18n/arabicCount';

interface Day { revenue: number; invoices: number; avg_ticket: number }
interface Kpi {
  today: Day; yesterday: Day; last_week: Day;
  vs_yesterday_pct: number | null; vs_last_week_pct: number | null;
  payment_split: { cash: number; card: number; other: number; cash_pct: number; card_pct: number };
  top_staff: { user_id: number; name_ar: string; name_en: string; role: string; total: number; invoices: number }[];
  trend?: { date: string; revenue: number }[];
  refunds?: { today_count: number; today_amount: number; week_count: number };
  shift_variance: { closed_shifts: number; net_difference: number; shifts_with_difference: number; worst_difference: number };
}

const Spark: React.FC<{ pts: { date: string; revenue: number }[]; label: string }> = ({ pts, label }) => {
  const w = 220, h = 48, max = Math.max(...pts.map((p) => p.revenue), 1);
  const xy = pts.map((p, i) => `${(i / Math.max(pts.length - 1, 1)) * w},${h - 4 - (p.revenue / max) * (h - 8)}`);
  return (
    <svg viewBox={`0 0 ${w} ${h}`} className="w-full h-16" preserveAspectRatio="none" role="img" aria-label={label} direction="ltr">
      <polyline points={xy.join(' ')} fill="none" stroke="#0f766e" strokeWidth="2" strokeLinejoin="round" />
      
    </svg>
  );
};

// pct chips use formatPct (Arabic-Indic digits in the Arabic UI), keeping the explicit plus.
const tone = (v: number | null) => (v == null ? 'text-slate-400' : v >= 0 ? 'text-emerald-700' : 'text-rose-700');

/** Owner-only KPI strip at the top of the dashboard. Read only; low stock comes from the existing dashboard summary. */
export const OwnerKpiPanel: React.FC<{ low: number | null }> = ({ low }) => {
  const { lang, money, selectedBranchId, setPage } = useApp();
  const ar = lang === 'ar';
  const [k, setK] = useState<Kpi | null>(null);

  useEffect(() => {
    const qs = selectedBranchId ? `?branch_id=${selectedBranchId}` : '';
    let stale = false;
    apiRequest<Kpi>(`/api/kpi/owner${qs}`).then((r) => { if (!stale) setK(r); }).catch(() => { if (!stale) setK(null); });
    return () => { stale = true; };
  }, [selectedBranchId]);

  if (!k) return null;
  const sv = k.shift_variance;
  const card = 'bg-white rounded-2xl border border-slate-200 p-4';
  return (
    <section data-testid="owner-kpi" aria-label={ar ? 'مؤشرات المالك' : 'Owner KPIs'} className="space-y-4 print-area document-sheet">
      <div className="flex items-center justify-between">
        <h2 className="text-sm font-bold text-slate-700">{ar ? 'ملخص المالك' : 'Owner summary'} <span dir="ltr" className="hidden print:inline text-xs font-normal text-slate-500">{formatDate(new Date(), lang)}</span></h2>
        <button type="button" data-testid="kpi-print" onClick={() => printPage(lang)} className="print:hidden text-xs px-3 py-1.5 min-h-10 rounded-lg border border-slate-200 bg-white hover:bg-slate-50">{ar ? 'طباعة / PDF' : 'Print / PDF'}</button>
      </div>
      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        {[
          { label: ar ? 'النهارده' : 'Today', d: k.today, p: null as number | null, sub: '' },
          { label: ar ? 'امبارح' : 'Yesterday', d: k.yesterday, p: k.vs_yesterday_pct, sub: ar ? 'النهارده مقارنة بامبارح' : 'today vs yesterday' },
          { label: ar ? 'نفس اليوم الأسبوع اللي فات' : 'Same day last week', d: k.last_week, p: k.vs_last_week_pct, sub: ar ? 'النهارده مقارنة بيه' : 'today vs that day' },
        ].map((c) => (
          <div key={c.label} className={card}>
            <div className="text-xs text-slate-500">{c.label}</div>
            <div className="text-2xl font-extrabold mt-1"><span dir="ltr" className="inline-block">{money(c.d.revenue)}</span></div>
            <div className="text-[11px] text-slate-500 mt-1">{ar ? arCountPhrase(Math.max(0, c.d.invoices), AR_INVOICES, (n) => formatNum(n, lang)) : `${formatNum(Math.max(0, c.d.invoices), lang)} ${Math.max(0, c.d.invoices) === 1 ? 'invoice' : 'invoices'}`} • {ar ? 'متوسط' : 'avg'} <span dir="ltr" className="inline-block">{money(c.d.avg_ticket)}</span></div>
            {c.sub && <div className={`text-sm font-bold mt-2 ${tone(c.p)}`}><span dir="ltr" className="inline-block">{c.p == null ? '—' : formatPct(c.p, lang, true)}</span> <span className="text-[11px] font-normal text-slate-500">{c.sub}</span></div>}
          </div>
        ))}
      </div>
      {k.trend && k.trend.length > 1 && (
        <div className={card} data-testid="kpi-trend">
          <div className="flex justify-between text-xs text-slate-500 mb-1">
            <span>{ar ? 'مبيعات آخر ٧ أيام' : 'Sales, last 7 days'}</span>
            <span dir="ltr">{formatDayMonth(k.trend[0].date, lang)} → {formatDayMonth(k.trend[k.trend.length - 1].date, lang)}</span>
          </div>
          <Spark pts={k.trend} label={ar ? 'اتجاه المبيعات آخر ٧ أيام' : '7-day sales trend'} />
        </div>
      )}
      <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-5 gap-4">
        <div className={card}>
          <div className="text-xs text-slate-500 mb-2">{ar ? 'كاش مقابل كارت النهارده' : 'Cash vs card today'}</div>
          <div className="h-2.5 rounded-full bg-slate-100 overflow-hidden flex" role="img" aria-label={`${ar ? 'نقدي' : 'cash'} ${formatPct(k.payment_split.cash_pct, lang)}`}>
            <div className="bg-teal-600" style={{ width: `${k.payment_split.cash_pct}%` }} />
            <div className="bg-sky-500" style={{ width: `${k.payment_split.card_pct}%` }} />
          </div>
          <div className="flex justify-between text-xs mt-2">
            <span>{ar ? 'كاش' : 'Cash'} <b dir="ltr" className="inline-block">{formatPct(k.payment_split.cash_pct, lang)}</b> <span dir="ltr" className="inline-block text-slate-500">{money(k.payment_split.cash)}</span></span>
            <span>{ar ? 'كارت' : 'Card'} <b dir="ltr" className="inline-block">{formatPct(k.payment_split.card_pct, lang)}</b> <span dir="ltr" className="inline-block text-slate-500">{money(k.payment_split.card)}</span></span>
          </div>
        </div>
        <div className={card}>
          <div className="text-xs text-slate-500 mb-2">{ar ? 'أعلى الموظفين مبيعا النهارده' : 'Top staff by sales today'}</div>
          <ol className="space-y-1 text-sm" data-testid="kpi-top-staff">
            {k.top_staff.length === 0 && <li className="text-slate-400 text-xs">{ar ? 'لا توجد مبيعات بعد' : 'No sales yet'}</li>}
            {k.top_staff.map((s, i) => (
              <li key={s.user_id} className="flex justify-between gap-2"><span className="min-w-0 break-words">{formatNum(i + 1, lang)}. {ar ? s.name_ar || s.name_en : s.name_en}</span><b dir="ltr" className="inline-block">{money(s.total)}</b></li>
            ))}
          </ol>
        </div>
        <div className={card}>
          <div className="text-xs text-slate-500 mb-2">{ar ? 'فرق الدرج آخر ٧ أيام' : 'Drawer variance, last 7 days'}</div>
          <div className={`text-2xl font-extrabold ${sv.net_difference < 0 ? 'text-rose-700' : sv.net_difference > 0 ? 'text-amber-700' : 'text-emerald-700'}`}><span dir="ltr" className="inline-block">{money(sv.net_difference)}</span></div>
          <div className="text-[11px] text-slate-500 mt-1">{formatNum(sv.closed_shifts, lang)} {ar ? 'شيفت مقفول' : 'closed shifts'} • {formatNum(sv.shifts_with_difference, lang)} {ar ? 'فيهم فرق' : 'with a difference'} • {ar ? 'أكبر فرق' : 'worst'} <span dir="ltr" className="inline-block">{money(sv.worst_difference)}</span></div>
        </div>
        <button type="button" onClick={() => setPage('inventory')} className={`${card} text-start cursor-pointer hover:border-teal-300`}>
          <div className="text-xs text-slate-500 mb-2">{ar ? 'أدوية ناقصة' : 'Low stock items'}</div>
          <div className={`text-3xl font-extrabold ${low ? 'text-amber-700' : 'text-emerald-700'}`}>{low == null ? '—' : formatNum(low, lang)}</div>
        </button>
        {k.refunds && (
          <div className={card} data-testid="kpi-refunds">
            <div className="text-xs text-slate-500 mb-2">{ar ? 'المرتجعات النهارده' : 'Refunds today'}</div>
            <div className={`text-3xl font-extrabold ${k.refunds.today_count ? 'text-rose-700' : 'text-emerald-700'}`}>{formatNum(k.refunds.today_count, lang)}</div>
            <div className="text-[11px] text-slate-500 mt-1"><span dir="ltr" className="inline-block">{money(k.refunds.today_amount)}</span> • {formatNum(k.refunds.week_count, lang)} {ar ? 'آخر ٧ أيام' : 'in 7 days'}</div>
          </div>
        )}
      </div>
    </section>
  );
};
