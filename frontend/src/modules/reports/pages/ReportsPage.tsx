import React, { useEffect, useState } from 'react';
import { FileDown, FileSpreadsheet } from 'lucide-react';
import { BarChart, Bar, XAxis, YAxis, Tooltip, ResponsiveContainer, CartesianGrid, LineChart, Line } from '@/shared/ui/charts';
import { apiDownload, apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { formatDate, formatDayMonth, formatNum, formatPct } from '@/shared/i18n/i18n';
import { AR_DAYS, arCountPhrase } from '@/shared/i18n/arabicCount';
import { ProfitLoss } from '@/modules/finance/components/ProfitLoss';
import { LoadError } from '@/shared/ui/LoadError';
import { SkeletonList } from '@/shared/ui/Skeleton';
import { ProductMovement } from '@/modules/inventory/components/ProductMovement';
import { VatTreatmentPanel } from '@/modules/reports/components/VatTreatmentPanel';
import { VatReturnPanel } from '@/modules/reports/components/VatReturnPanel';
import { localIsoDate, localIsoMonth } from '@/shared/i18n/localDate';
import { hasAnyRole, isOwnerRole } from '@/shared/lib/roles';
import { MonthField } from '@/shared/ui/MonthField';

const REPORT_EXPORTS = [
  { id: 'sales', en: 'Sales & Profit Report', ar: 'تقرير المبيعات والأرباح' },
  { id: 'sales_by_medicine', en: 'Sales by Medicine (period)', ar: 'المبيعات لكل صنف (للفترة)' },
  { id: 'sales_by_customer', en: 'Sales by Customer (period)', ar: 'المبيعات لكل عميل (للفترة)' },
  { id: 'expiry_action', en: 'Expiry Action List', ar: 'قائمة الصلاحية لكل دفعة' },
  { id: 'inventory', en: 'Inventory Valuation', ar: 'تقييم المخزون' },
  { id: 'low_stock', en: 'Low-Stock Medicines', ar: 'تقرير النواقص' },
  { id: 'expired', en: 'Expired & Near-Expiry', ar: 'المنتهي وقريب الصلاحية' },
  { id: 'financial', en: 'Financial & Expenses', ar: 'التقرير المالي والمصروفات' },
  { id: 'suppliers', en: 'Suppliers & Payables', ar: 'تقرير الموردين' },
  { id: 'purchases', en: 'Purchase Orders', ar: 'تقرير أوامر الشراء' },
  { id: 'daily_profit', en: 'Daily Sales & Profit (period)', ar: 'المبيعات والربح يوم بيوم (للفترة)' },
  { id: 'payables_aging', en: 'Supplier Payables Aging', ar: 'أعمار مستحقات الموردين' },
];

// Medicine categories are free text in the catalogue; the built-in ones get an Arabic label, anything else shows as typed.
export const CATEGORY_AR: Record<string, string> = {
  Analgesics: 'مسكنات', Antibiotics: 'مضادات حيوية', Cardiovascular: 'القلب والأوعية', Diabetes: 'السكري',
  Gastrointestinal: 'الجهاز الهضمي', Respiratory: 'الجهاز التنفسي', Anticoagulants: 'مضادات التجلط', 'Cold & Flu': 'البرد والإنفلونزا',
  Vitamins: 'فيتامينات', Topical: 'موضعي', Allergy: 'الحساسية', 'First Aid': 'إسعافات أولية', General: 'عام',
};

// Plain HTML legend: recharts' own Legend costs ~3 KB gzip for what two coloured dots do.
/** The report counts each medicine in its smallest sellable unit: tablets when it can be split, boxes otherwise. */
function unitWord(unit: string, lang: string): string {
  if (lang !== 'ar') return unit === 'tablet' ? 'tablets' : 'boxes';
  return unit === 'tablet' ? 'قرص' : 'علبة';
}

function ChartLegend({ items }: { items: { label: string; color: string }[] }) {
  return (
    <div className="flex justify-center gap-4 pt-2 text-xs text-slate-600" data-testid="chart-legend">
      {items.map((i) => (
        <span key={i.label} className="inline-flex items-center gap-1.5">
          <span className="inline-block h-2.5 w-2.5 rounded-sm" style={{ background: i.color }} />
          {i.label}
        </span>
      ))}
    </div>
  );
}

export const ReportsPage: React.FC = () => {
  const { user, lang, pick, money, selectedBranchId, notify, t } = useApp();
  const [data, setData] = useState<any>(null);
  const [err, setErr] = useState('');
  const [loading, setLoading] = useState(true);
  const [tick, setTick] = useState(0);
  const retry = () => { setErr(''); setTick((t) => t + 1); };
  const [anFrom, setAnFrom] = useState(() => {
    const d = new Date();
    d.setDate(d.getDate() - 29);
    return localIsoDate(d);
  });
  const [anTo, setAnTo] = useState(localIsoDate());
  const canViewStaff = !!user?.permissions?.view_staff;
  const today = localIsoDate();
  const monthStart = `${today.slice(0, 8)}01`;
  const [empFrom, setEmpFrom] = useState(monthStart);
  const [empTo, setEmpTo] = useState(today);
  const [empData, setEmpData] = useState<any>(null);
  const anRangeBad = !anFrom || !anTo || anFrom > anTo;
  const empRangeBad = !empFrom || !empTo || empFrom > empTo;
  const rangeMsg = lang === 'ar' ? 'تاريخ البداية لازم يكون قبل تاريخ النهاية' : 'The start date must be on or before the end date';
  const [branchCmp, setBranchCmp] = useState<any>(null);
  const [expiryBr, setExpiryBr] = useState<any>(null);
  const isOwner = isOwnerRole(user?.role);
  // Exports the API refuses below the owner: the financial report needs see_profit, the payables aging is
  // admin/owner only (check_export_access). A card the server answers 403 for is not offered.
  const canSeeProfit = isOwner || user?.permissions?.see_profit === true;

  useEffect(() => {
    if (!anFrom || !anTo || anFrom > anTo) return;
    const qs = new URLSearchParams({ date_from: anFrom, date_to: anTo });
    if (selectedBranchId) qs.set('branch_id', String(selectedBranchId));
    setLoading(true);
    // leaving the screen or changing the range/branch cancels the older request, so a slow late answer cannot overwrite newer data
    const ctl = new AbortController();
    apiRequest(`/api/reports/analytics?${qs.toString()}`, { signal: ctl.signal })
      .then((d) => { setData(d); setErr(''); })
      .catch((e: any) => { if (e?.name !== 'AbortError') setErr(e?.message || 'تعذر تحميل التقرير'); })
      .finally(() => { if (!ctl.signal.aborted) setLoading(false); });
    return () => ctl.abort();
  }, [selectedBranchId, anFrom, anTo, tick]);

  const [expiryData, setExpiryData] = useState<any>(null);
  useEffect(() => {
    if (!anFrom || !anTo || anFrom > anTo) return;
    const qs = new URLSearchParams();
    if (selectedBranchId) qs.set('branch_id', String(selectedBranchId));
    const ctl = new AbortController();
    apiRequest(`/api/reports/expiry-action?${qs.toString()}`, { signal: ctl.signal })
      .then(setExpiryData)
      .catch((e: any) => { if (e?.name !== 'AbortError') setExpiryData(null); });
    return () => ctl.abort();
  }, [selectedBranchId, anFrom, anTo]);

  const [medData, setMedData] = useState<any>(null);
  useEffect(() => {
    if (!anFrom || !anTo || anFrom > anTo) return;
    const qs = new URLSearchParams({ date_from: anFrom, date_to: anTo });
    if (selectedBranchId) qs.set('branch_id', String(selectedBranchId));
    const ctl = new AbortController();
    apiRequest(`/api/reports/sales-by-medicine?${qs.toString()}`, { signal: ctl.signal })
      .then(setMedData)
      .catch((e: any) => { if (e?.name !== 'AbortError') setMedData(null); });
    return () => ctl.abort();
  }, [selectedBranchId, anFrom, anTo]);

  useEffect(() => {
    if (!isOwner || !anFrom || !anTo || anFrom > anTo) return;
    const qs = new URLSearchParams({ date_from: anFrom, date_to: anTo });
    const ctl = new AbortController();
    apiRequest(`/api/reports/branch-comparison?${qs.toString()}`, { signal: ctl.signal })
      .then(setBranchCmp)
      .catch((e) => { if (e?.name !== 'AbortError') notify(e.message, 'error'); });
    return () => ctl.abort();
  }, [isOwner, anFrom, anTo]);


  const canSeeCost = hasAnyRole(user?.role, ['admin', 'pharmacist', 'inventory_manager']);
  useEffect(() => {
    if (!canSeeCost) return;
    const ctl = new AbortController();
    apiRequest('/api/reports/expiry-by-branch', { signal: ctl.signal }).then(setExpiryBr).catch(() => {});
    return () => ctl.abort();
  }, [canSeeCost]);


  const pctBadge = (v: number | null | undefined) => {
    if (v === null || v === undefined) return <span className="text-slate-400">-</span>;
    return (
      <span className={`font-bold ${v >= 0 ? 'text-emerald-700' : 'text-rose-700'}`} dir="ltr">
        {v >= 0 ? '▲' : '▼'} {formatPct(v, lang)}
      </span>
    );
  };

  const setLastDays = (n: number) => {
    const end = new Date();
    const start = new Date();
    start.setDate(end.getDate() - (n - 1));
    setAnFrom(localIsoDate(start));
    setAnTo(localIsoDate(end));
  };

  const delta = (key: string) => {
    const v = data?.change_pct?.[key];
    if (v === null || v === undefined) {
      return <div className="text-[11px] text-slate-500 mt-1">{lang === 'ar' ? 'لا مقارنة (الفترة السابقة صفر)' : 'No comparison (previous period is zero)'}</div>;
    }
    const up = v >= 0;
    return (
      <div className={`text-[11px] font-bold mt-1 ${up ? 'text-emerald-700' : 'text-rose-700'}`} dir="ltr">
        {up ? '▲' : '▼'} {formatPct(Math.abs(v), lang)}
        <span className="font-normal text-slate-500" dir={lang === 'ar' ? 'rtl' : 'ltr'}> {lang === 'ar' ? 'عن الفترة السابقة' : 'vs previous period'}</span>
      </div>
    );
  };

  useEffect(() => {
    if (!canViewStaff || empRangeBad) return;
    const qs = new URLSearchParams({ date_from: empFrom, date_to: empTo });
    if (selectedBranchId) qs.set('branch_id', String(selectedBranchId));
    const ctl = new AbortController();
    apiRequest(`/api/reports/employee-sales?${qs.toString()}`, { signal: ctl.signal })
      .then(setEmpData)
      .catch((e) => { if (e?.name !== 'AbortError') notify(e.message, 'error'); });
    return () => ctl.abort();
  }, [canViewStaff, empRangeBad, empFrom, empTo, selectedBranchId]);

  const [attMonth, setAttMonth] = useState(() => localIsoMonth());
  const dl = async (type: string, fmt: 'pdf' | 'xlsx') => {
    try {
      const qs = new URLSearchParams({ report_type: type, fmt, lang });
      if (type === 'attendance') qs.set('month', attMonth);
      if (type === 'daily_profit' || type === 'sales' || type === 'sales_by_medicine' || type === 'sales_by_customer' || type === 'purchases' || type === 'financial') {
        if (anRangeBad) { notify(rangeMsg, 'error'); return; }
        qs.set('date_from', anFrom);
        qs.set('date_to', anTo);
      }
      if (selectedBranchId) qs.set('branch_id', String(selectedBranchId));
      await apiDownload(`/api/reports/export?${qs.toString()}`, `pharmacore_${type}.${fmt}`);
    } catch (err: any) {
      notify(err.message, 'error');
    }
  };

  const sum = data?.summary || {};
  const catData = (data?.category_breakdown || []).map((c: any) => ({ ...c, label: lang === 'ar' ? CATEGORY_AR[c.category] || c.category : c.category }));

  return (
    <div className="space-y-6">
      {/* Export Center */}
      <div className="bg-white rounded-2xl border border-slate-200 p-5">
        <h3 className="font-bold text-slate-900 mb-3">
          {lang === 'ar' ? 'مركز تصدير التقارير (PDF و Excel)' : 'One-Click Export Center (PDF & Excel)'}
        </h3>
        <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-3 gap-3">
          {canViewStaff && (
            <div className="p-3.5 rounded-2xl bg-slate-50 border border-slate-200/80 flex flex-col justify-between gap-2.5 min-w-0">
              <div className="text-xs font-bold text-slate-800 flex flex-wrap items-center justify-between gap-2">
                <span>{lang === 'ar' ? 'تقرير الحضور (شيت المرتبات)' : 'Attendance (payroll sheet)'}</span>
                <MonthField ariaLabel={lang === 'ar' ? 'الشهر' : 'Month'} value={attMonth} onChange={(v) => setAttMonth(v)} className="px-2 py-1 rounded-lg border border-slate-200 text-[11px] font-normal bg-white" />
              </div>
              <div className="flex items-center justify-end gap-1.5 shrink-0">
                <button
                  onClick={() => dl('attendance', 'pdf')}
                  className="inline-flex items-center gap-1 px-2.5 py-1.5 min-h-9 rounded-lg bg-rose-600 hover:bg-rose-700 text-white text-[11px] font-bold cursor-pointer whitespace-nowrap"
                >
                  <FileDown className="w-3.5 h-3.5" /> PDF
                </button>
                <button
                  onClick={() => dl('attendance', 'xlsx')}
                  className="inline-flex items-center gap-1 px-2.5 py-1.5 min-h-9 rounded-lg bg-emerald-700 hover:bg-emerald-800 text-white text-[11px] font-bold cursor-pointer whitespace-nowrap"
                >
                  <FileSpreadsheet className="w-3.5 h-3.5" /> Excel
                </button>
              </div>
            </div>
          )}
          {REPORT_EXPORTS.filter((r) => (r.id !== 'daily_profit' || sum.total_profit !== undefined) && (r.id !== 'financial' || canSeeProfit) && (r.id !== 'payables_aging' || isOwner)).map((r) => (
            <div key={r.id} className="p-3.5 rounded-2xl bg-slate-50 border border-slate-200/80 flex flex-col justify-between gap-2.5 min-w-0">
              <div className="text-xs font-bold text-slate-800">{lang === 'ar' ? r.ar : r.en}</div>
              <div className="flex items-center justify-end gap-1.5 shrink-0">
                <button
                  onClick={() => dl(r.id, 'pdf')}
                  className="inline-flex items-center gap-1 px-2.5 py-1.5 min-h-9 rounded-lg bg-rose-600 hover:bg-rose-700 text-white text-[11px] font-bold cursor-pointer whitespace-nowrap"
                >
                  <FileDown className="w-3.5 h-3.5" /> PDF
                </button>
                <button
                  onClick={() => dl(r.id, 'xlsx')}
                  className="inline-flex items-center gap-1 px-2.5 py-1.5 min-h-9 rounded-lg bg-emerald-700 hover:bg-emerald-800 text-white text-[11px] font-bold cursor-pointer whitespace-nowrap"
                >
                  <FileSpreadsheet className="w-3.5 h-3.5" /> Excel
                </button>
              </div>
            </div>
          ))}
        </div>
      </div>

      {/* Period filter */}
      <div className="bg-white rounded-2xl border border-slate-200 p-4 flex flex-wrap items-center justify-between gap-3">
        <div>
          {err && <LoadError onRetry={retry} />}
          {!err && loading && !data && <SkeletonList label={lang === 'ar' ? 'جاري تحميل التحليلات' : 'Loading analytics'} />}
          <h3 className="font-bold text-slate-900 text-sm">{lang === 'ar' ? 'تحليلات المبيعات' : 'Sales Analytics'}</h3>
          {data?.previous_period && (
            <p className="text-[11px] text-slate-500">
              {lang === 'ar' ? 'المقارنة مع الفترة السابقة:' : 'Compared with:'} <bdi>{formatDate(data.previous_period.date_from, lang)} → {formatDate(data.previous_period.date_to, lang)}</bdi>
            </p>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-2 text-xs">
          {[7, 30, 90].map((n) => (
            <button key={n} onClick={() => setLastDays(n)} className="px-2.5 py-1.5 min-h-10 rounded-lg border border-slate-200 hover:bg-slate-50 font-bold cursor-pointer">
              {lang === 'ar' ? `آخر ${arCountPhrase(n, AR_DAYS, (v) => formatNum(v, lang))}` : `Last ${n} days`}
            </button>
          ))}
          <input type="date" aria-label={lang === 'ar' ? 'من تاريخ' : 'From date'} value={anFrom} onChange={(e) => setAnFrom(e.target.value)} className="px-2.5 py-1.5 rounded-lg border border-slate-200" />
          <span className="text-slate-400">→</span>
          <input type="date" aria-label={lang === 'ar' ? 'إلى تاريخ' : 'To date'} value={anTo} onChange={(e) => setAnTo(e.target.value)} className="px-2.5 py-1.5 rounded-lg border border-slate-200" />
        </div>
        {anRangeBad && <p role="alert" data-testid="an-range-error" className="basis-full text-xs font-bold text-rose-700">{rangeMsg}</p>}
      </div>

      {/* Summary KPIs */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
        <div className="bg-white p-4 rounded-2xl border border-slate-200">
          <div className="text-xs text-slate-500">{lang === 'ar' ? 'إجمالي المبيعات (شامل الضريبة)' : 'Total Revenue (incl. VAT)'}</div>
          <div className="text-xl sm:text-2xl font-extrabold text-slate-900 mt-1">{money(sum.total_sales)}</div>
          <div className="text-[11px] text-slate-500 mt-0.5">{lang === 'ar' ? 'بعد الخصومات، وشامل الضريبة اللي اتحصّلت' : 'After discounts, including the VAT collected'}</div>
          {delta('total_sales')}
        </div>
        {sum.total_profit !== undefined && (
          <div className="bg-white p-4 rounded-2xl border border-slate-200">
            <div className="text-xs text-slate-500">{lang === 'ar' ? 'إجمالي الربح' : 'Gross Profit'}</div>
            <div className="text-xl sm:text-2xl font-extrabold text-teal-700 mt-1">{money(sum.total_profit)}</div>
            {delta('total_profit')}
          </div>
        )}
        <div className="bg-white p-4 rounded-2xl border border-slate-200">
          <div className="text-xs text-slate-500">{lang === 'ar' ? 'الفواتير المكتملة' : 'Completed Invoices'}</div>
          <div className="text-xl sm:text-2xl font-extrabold text-slate-900 mt-1">{formatNum(Math.max(0, sum.total_transactions || 0), lang)}</div>
          {delta('total_transactions')}
        </div>
        <div className="bg-white p-4 rounded-2xl border border-slate-200">
          <div className="text-xs text-slate-500">{lang === 'ar' ? 'متوسط الفاتورة' : 'Average Basket'}</div>
          <div className="text-xl sm:text-2xl font-extrabold text-indigo-700 mt-1">{money(sum.avg_ticket)}</div>
          {delta('avg_ticket')}
        </div>
      </div>

      {/* What each total includes. The summary is gross of the VAT and the medicine table is net of it, so they differ
          by the tax the shop only collects: a reader comparing the two must not have to work that out. */}
      {sum.tax_collected !== undefined && (
        <div className="text-xs text-slate-700 bg-slate-50 border border-slate-200 rounded-xl px-3 py-2" data-testid="sales-basis-note">
          {lang === 'ar'
            ? `المبيعات فوق شامل الضريبة: ${money(sum.tax_collected)} ضريبة قيمة مضافة اتحصّلت في الفترة. المبيعات لكل صنف تحت من غير الضريبة، عشان كده إجماليها ${money(sum.sales_excluding_tax)}.`
            : `The revenue above includes VAT: ${money(sum.tax_collected)} was collected for the period. The per-medicine revenue below excludes it, so it totals ${money(sum.sales_excluding_tax)}.`}
        </div>
      )}

      {/* Daily sales and profit */}
      <div className="bg-white rounded-2xl border border-slate-200 p-5">
        <h3 className="font-bold text-slate-900 mb-4">{lang === 'ar' ? 'المبيعات والربح يوم بيوم' : 'Daily Sales and Profit (EGP)'}</h3>
        <div className="h-64" dir="ltr">
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={data?.daily || []}>
              <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
              <XAxis dataKey="date" tick={{ fontSize: 10 }} tickFormatter={(v: string) => formatDayMonth(v, lang)} />
              <YAxis tick={{ fontSize: 11 }} tickFormatter={(v: number) => formatNum(v, lang)} />
              <Tooltip formatter={(v: any) => formatNum(Number(v), lang, 2)} labelFormatter={(l: any) => formatDate(String(l), lang)} />
              <Line type="monotone" dataKey="sales" name={lang === 'ar' ? 'المبيعات' : 'Sales'} stroke="#0d9488" strokeWidth={2} dot={false} />
              {sum.total_profit !== undefined && (
                <Line type="monotone" dataKey="profit" name={lang === 'ar' ? 'الربح' : 'Profit'} stroke="#4f46e5" strokeWidth={2} dot={false} />
              )}
            </LineChart>
          </ResponsiveContainer>
        </div>
        <ChartLegend items={[{ label: lang === 'ar' ? 'المبيعات' : 'Sales', color: '#0d9488' }, ...(sum.total_profit !== undefined ? [{ label: lang === 'ar' ? 'الربح' : 'Profit', color: '#4f46e5' }] : [])]} />
      </div>

      {/* Every medicine sold in the period: the same rows and totals the exported sheet carries */}
      <div className="bg-white rounded-2xl border border-slate-200 overflow-hidden">
        <div className="p-5 pb-3 flex items-start justify-between gap-3 flex-wrap">
          <div>
            <h3 className="font-bold text-slate-900">{lang === 'ar' ? 'المبيعات لكل صنف في الفترة' : 'Sales by Medicine (period)'}</h3>
            <p className="text-[11px] text-slate-500 mt-0.5">
              {lang === 'ar'
                ? 'كل صنف اتباع في الفترة، صافي بعد المرتجعات، وبنفس أرقام الدفتر وشيت التصدير'
                : 'Every medicine sold in the period, net of refunds, the same numbers as the ledger and the exported sheet'}
            </p>
          </div>
          {medData?.totals && (
            <div className="text-xs text-slate-600">
              <bdi className="font-bold text-slate-900">{formatNum(medData.totals.medicines, lang)}</bdi>{' '}
              {lang === 'ar' ? 'صنف' : 'medicines'}
            </div>
          )}
        </div>
        <div className="overflow-auto max-h-96">
          <table className="w-full text-xs" data-testid="sales-by-medicine-table">
            <thead className="bg-slate-50 text-slate-500">
              <tr>
                <th scope="col" className="px-4 py-3 text-start">{lang === 'ar' ? 'الصنف' : 'Medicine'}</th>
                <th scope="col" className="px-4 py-3 text-end">{lang === 'ar' ? 'الكمية' : 'Qty sold'}</th>
                <th scope="col" className="px-4 py-3 text-end">{lang === 'ar' ? 'الإيراد (من غير الضريبة)' : 'Revenue (excl. VAT)'}</th>
                {canSeeProfit && <th scope="col" className="px-4 py-3 text-end hidden sm:table-cell">{lang === 'ar' ? 'الربح' : 'Profit'}</th>}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {(medData?.rows || []).map((m: any) => (
                <tr key={m.medicine_id} className="hover:bg-slate-50/70">
                  <td className="px-4 py-2.5 font-semibold text-slate-800">{pick(m.name_en, m.name_ar)}</td>
                  <td className="px-4 py-2.5 text-end text-slate-700 whitespace-nowrap">
                    <bdi>{formatNum(m.units_sold, lang)}</bdi> {unitWord(m.unit, lang)}
                  </td>
                  <td className="px-4 py-2.5 text-end font-bold text-teal-700 whitespace-nowrap">{money(m.revenue)}</td>
                  {canSeeProfit && <td className="px-4 py-2.5 text-end font-semibold text-indigo-700 whitespace-nowrap hidden sm:table-cell">{money(m.profit)}</td>}
                </tr>
              ))}
              {(!medData?.rows || medData.rows.length === 0) && (
                <tr><td colSpan={canSeeProfit ? 4 : 3} className="px-4 py-6 text-center text-xs text-slate-500">{lang === 'ar' ? 'لا توجد مبيعات في الفترة دي' : 'No sales in this period.'}</td></tr>
              )}
            </tbody>
            {(medData?.rows?.length ?? 0) > 0 && (
              <tfoot className="bg-slate-50 text-xs font-bold">
                <tr>
                  <td className="px-4 py-3">{lang === 'ar' ? 'الإجمالي' : 'Total'}</td>
                  <td className="px-4 py-3 text-end text-slate-700">
                    {(medData.totals.units_by_unit || []).map((u: any) => `${formatNum(u.units_sold, lang)} ${unitWord(u.unit, lang)}`).join(' · ')}
                  </td>
                  <td className="px-4 py-3 text-end text-teal-800 whitespace-nowrap">{money(medData.totals.revenue)}</td>
                  {canSeeProfit && <td className="px-4 py-3 text-end text-indigo-800 whitespace-nowrap hidden sm:table-cell">{money(medData.totals.profit)}</td>}
                </tr>
              </tfoot>
            )}
          </table>
        </div>
      </div>

      {/* Which batch to act on: the shelf list, with what it would still sell for (never cost) */}
      <div className="bg-white rounded-2xl border border-slate-200 overflow-hidden">
        <div className="p-5 pb-3 flex items-start justify-between gap-3 flex-wrap">
          <div>
            <h3 className="font-bold text-slate-900">{lang === 'ar' ? 'الصلاحية: الدفعات اللي محتاجة تصرف' : 'Expiry: batches to act on'}</h3>
            <p className="text-[11px] text-slate-500 mt-0.5">
              {lang === 'ar'
                ? 'كل دفعة منتهية أو قريبة الانتهاء في فرعك، بالكمية القابلة للبيع وقيمتها بسعر البيع، والمورد وهل ترجع له'
                : 'Every expired or soon-to-expire batch in your branch, in sellable units and at shelf price, with the supplier and whether it can go back'}
            </p>
          </div>
          {expiryData?.totals && (
            <div className="text-xs text-slate-600">
              <bdi className="font-bold text-slate-900">{formatNum(expiryData.totals.batches, lang)}</bdi>{' '}
              {lang === 'ar' ? 'دفعة' : 'batches'} · <bdi className="font-bold text-rose-700">{money(expiryData.totals.sale_value)}</bdi>
            </div>
          )}
        </div>
        <div className="overflow-auto max-h-96">
          <table className="w-full text-xs" data-testid="expiry-action-table">
            <thead className="bg-slate-50 text-slate-500">
              <tr>
                <th scope="col" className="px-4 py-3 text-start">{lang === 'ar' ? 'الصنف' : 'Medicine'}</th>
                <th scope="col" className="px-4 py-3 text-end">{lang === 'ar' ? 'الأيام' : 'Days'}</th>
                <th scope="col" className="px-4 py-3 text-end">{lang === 'ar' ? 'الكمية' : 'Qty'}</th>
                <th scope="col" className="px-4 py-3 text-end">{lang === 'ar' ? 'قيمة البيع' : 'Sale value'}</th>
                <th scope="col" className="px-4 py-3 text-start hidden sm:table-cell">{lang === 'ar' ? 'المورد' : 'Supplier'}</th>
                <th scope="col" className="px-4 py-3 text-start hidden sm:table-cell">{lang === 'ar' ? 'الإجراء' : 'Action'}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {(expiryData?.rows || []).map((b: any) => (
                <tr key={b.batch_id} className="hover:bg-slate-50/70">
                  <td className="px-4 py-2.5">
                    <div className="font-semibold text-slate-800">{pick(b.name_en, b.name_ar)}</div>
                    <div className="text-[11px] text-slate-500" dir="ltr">{b.batch_number} · {b.expiry_date}</div>
                  </td>
                  <td className={`px-4 py-2.5 text-end font-bold whitespace-nowrap ${b.days_left <= 0 ? 'text-rose-700' : b.days_left <= 30 ? 'text-amber-700' : 'text-slate-600'}`}>
                    <bdi>{formatNum(b.days_left, lang)}</bdi>
                  </td>
                  <td className="px-4 py-2.5 text-end text-slate-700 whitespace-nowrap">
                    <bdi>{formatNum(b.quantity, lang)}</bdi> {lang === 'ar' ? 'علبة' : 'box'}
                    {b.loose_units > 0 && <span className="text-slate-500"> + <bdi>{formatNum(b.loose_units, lang)}</bdi> {lang === 'ar' ? 'قرص' : 'tab'}</span>}
                  </td>
                  <td className="px-4 py-2.5 text-end font-bold text-teal-700 whitespace-nowrap">{money(b.sale_value)}</td>
                  <td className="px-4 py-2.5 text-slate-700 hidden sm:table-cell">
                    {b.supplier_name_en || b.supplier_name_ar ? pick(b.supplier_name_en, b.supplier_name_ar) : '-'}
                  </td>
                  <td className="px-4 py-2.5 hidden sm:table-cell">
                    <span className={`px-2 py-0.5 rounded-lg font-bold ${b.bucket === 'expired' ? 'bg-rose-50 text-rose-700' : b.bucket === 'within_30' ? 'bg-amber-50 text-amber-700' : 'bg-slate-100 text-slate-600'}`}>
                      {b.bucket === 'expired'
                        ? (lang === 'ar' ? 'شيلها من الرف' : 'Pull it')
                        : b.returnable
                          ? (lang === 'ar' ? 'رجّعها للمورد' : 'Return to supplier')
                          : (lang === 'ar' ? 'خصم أو صرف' : 'Discount or push')}
                    </span>
                  </td>
                </tr>
              ))}
              {(!expiryData?.rows || expiryData.rows.length === 0) && (
                <tr><td colSpan={6} className="px-4 py-6 text-center text-xs text-slate-500">{lang === 'ar' ? 'لا توجد دفعات منتهية أو قريبة الانتهاء' : 'No expired or near-expiry batches.'}</td></tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      {/* Branch comparison (owner) */}
      {isOwner && (branchCmp?.branches?.length ?? 0) > 1 && (
        <div className="bg-white rounded-2xl border border-slate-200 overflow-hidden">
          <div className="p-5 border-b border-slate-100">
            <h3 className="font-bold text-slate-900">{lang === 'ar' ? 'مقارنة الفروع' : 'Branch Comparison'}</h3>
            <p className="text-xs text-slate-500">
              {lang === 'ar' ? 'مبيعات كل فرع في الفترة المختارة، والتغيير عن الفترة السابقة' : 'Each branch for the selected period, with change against the previous period'}
            </p>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="bg-slate-50 text-xs text-slate-500">
                <tr>
                  <th scope="col" className="px-4 py-3 text-start">{lang === 'ar' ? 'الفرع' : 'Branch'}</th>
                  <th scope="col" className="px-4 py-3 text-end">{lang === 'ar' ? 'المبيعات' : 'Sales'}</th>
                  <th scope="col" className="px-4 py-3 text-end">{lang === 'ar' ? 'التغيير' : 'Change'}</th>
                  {branchCmp.totals.total_profit !== undefined && <th scope="col" className="px-4 py-3 text-end">{lang === 'ar' ? 'الربح' : 'Profit'}</th>}
                  {branchCmp.totals.total_profit !== undefined && <th scope="col" className="px-4 py-3 text-end">{lang === 'ar' ? 'الهامش' : 'Margin'}</th>}
                  <th scope="col" className="px-4 py-3 text-end">{lang === 'ar' ? 'الفواتير' : 'Invoices'}</th>
                  <th scope="col" className="px-4 py-3 text-end">{lang === 'ar' ? 'متوسط الفاتورة' : 'Avg invoice'}</th>
                  <th scope="col" className="px-4 py-3 text-start w-40">{lang === 'ar' ? 'الحصة' : 'Share'}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {branchCmp.branches.map((b: any) => (
                  <tr key={b.branch_id}>
                    <td className="px-4 py-3 font-bold text-slate-900">{pick(b.name_en, b.name_ar)}</td>
                    <td className="px-4 py-3 text-end font-bold text-teal-700 whitespace-nowrap">{money(b.total_sales)}</td>
                    <td className="px-4 py-3 text-end text-xs">{pctBadge(b.sales_change_pct)}</td>
                    {b.total_profit !== undefined && <td className="px-4 py-3 text-end text-xs font-semibold text-indigo-700 whitespace-nowrap">{money(b.total_profit)}</td>}
                    {b.margin_pct !== undefined && <td className="px-4 py-3 text-end text-xs" dir="ltr">{formatPct(b.margin_pct, lang)}</td>}
                    <td className="px-4 py-3 text-end text-xs font-bold text-slate-700">{formatNum(Math.max(0, b.invoices), lang)}</td>
                    <td className="px-4 py-3 text-end text-xs text-slate-600 whitespace-nowrap">{money(b.avg_ticket)}</td>
                    <td className="px-4 py-3">
                      <div className="h-2 rounded-full bg-slate-100 overflow-hidden">
                        <div className="h-full bg-teal-600" style={{ width: `${Math.min(100, b.share_pct)}%` }} />
                      </div>
                      <div className="text-[11px] text-slate-500 mt-1">{formatPct(b.share_pct, lang)}</div>
                    </td>
                  </tr>
                ))}
              </tbody>
              <tfoot className="bg-slate-50 text-xs font-bold">
                <tr>
                  <td className="px-4 py-3">{lang === 'ar' ? 'الإجمالي' : 'Total'}</td>
                  <td className="px-4 py-3 text-end text-teal-700">{money(branchCmp.totals.total_sales)}</td>
                  <td></td>
                  {branchCmp.totals.total_profit !== undefined && <td className="px-4 py-3 text-end text-indigo-700">{money(branchCmp.totals.total_profit)}</td>}
                  {branchCmp.totals.total_profit !== undefined && <td></td>}
                  <td className="px-4 py-3 text-end">{formatNum(Math.max(0, branchCmp.totals.invoices), lang)}</td>
                  <td></td>
                  <td></td>
                </tr>
              </tfoot>
            </table>
          </div>
        </div>
      )}

      {canSeeCost && (expiryBr?.branches?.length ?? 0) > 0 && (
        <div className="bg-white rounded-2xl border border-slate-200 overflow-hidden">
          <div className="p-5 border-b border-slate-100">
            <h3 className="font-bold text-slate-900">{lang === 'ar' ? 'قيمة الصلاحية المعرضة للخسارة حسب الفرع' : 'Expiry Value at Risk by Branch'}</h3>
            <p className="text-xs text-slate-500">
              {lang === 'ar' ? `بسعر التكلفة: المنتهي وما ينتهي خلال ${arCountPhrase(expiryBr.near_expiry_days, AR_DAYS, (v) => formatNum(v, lang))}` : `At cost: expired stock and stock expiring within ${expiryBr.near_expiry_days} days`}
            </p>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="bg-slate-50 text-slate-500 text-xs">
                <tr>
                  <th scope="col" className="px-4 py-3 text-start">{lang === 'ar' ? 'الفرع' : 'Branch'}</th>
                  <th scope="col" className="px-4 py-3 text-end">{lang === 'ar' ? 'منتهي' : 'Expired'}</th>
                  <th scope="col" className="px-4 py-3 text-end">{lang === 'ar' ? 'قريب الانتهاء' : 'Near expiry'}</th>
                  <th scope="col" className="px-4 py-3 text-end">{lang === 'ar' ? 'الإجمالي' : 'Total'}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {expiryBr.branches.map((b: any) => (
                  <tr key={b.branch_id}>
                    <td className="px-4 py-3 font-bold text-slate-800">{lang === 'ar' ? b.name_ar || b.name_en : b.name_en}</td>
                    <td className="px-4 py-3 text-end text-rose-700">{money(b.expired_value)} <span className="text-slate-500 text-xs">({formatNum(b.expired_batches, lang)})</span></td>
                    <td className="px-4 py-3 text-end text-amber-700">{money(b.near_value)} <span className="text-slate-500 text-xs">({formatNum(b.near_batches, lang)})</span></td>
                    <td className="px-4 py-3 text-end font-bold">{money(b.total_at_risk)}</td>
                  </tr>
                ))}
              </tbody>
              <tfoot className="bg-slate-50 font-bold">
                <tr>
                  <td className="px-4 py-3">{lang === 'ar' ? 'الإجمالي' : 'Total'}</td>
                  <td className="px-4 py-3 text-end text-rose-700">{money(expiryBr.totals.expired_value)}</td>
                  <td className="px-4 py-3 text-end text-amber-700">{money(expiryBr.totals.near_value)}</td>
                  <td className="px-4 py-3 text-end">{money(expiryBr.totals.total_at_risk)}</td>
                </tr>
              </tfoot>
            </table>
          </div>
        </div>
      )}

      <ProfitLoss />
      <ProductMovement />

      {/* Category Revenue Chart */}
      <div className="bg-white rounded-2xl border border-slate-200 p-5">
        <h3 className="font-bold text-slate-900 mb-4">{lang === 'ar' ? 'الإيراد والربح حسب التصنيف الدوائي' : 'Revenue and Profit by Medicine Category (EGP)'}</h3>
        <div className="h-64" dir="ltr">
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={catData}>
              <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
              <XAxis dataKey="label" tick={{ fontSize: 11 }} />
              <YAxis tick={{ fontSize: 11 }} tickFormatter={(v: number) => formatNum(v, lang)} />
              <Tooltip formatter={(v: any) => formatNum(Number(v), lang, 2)} />
              <Bar dataKey="revenue" name={lang === 'ar' ? 'الإيراد' : 'Revenue'} fill="#0d9488" radius={[8, 8, 0, 0]} />
              {sum.total_profit !== undefined && <Bar dataKey="profit" name={lang === 'ar' ? 'الربح' : 'Profit'} fill="#4f46e5" radius={[8, 8, 0, 0]} />}
            </BarChart>
          </ResponsiveContainer>
        </div>
        <ChartLegend items={[{ label: lang === 'ar' ? 'الإيراد' : 'Revenue', color: '#0d9488' }, ...(sum.total_profit !== undefined ? [{ label: lang === 'ar' ? 'الربح' : 'Profit', color: '#4f46e5' }] : [])]} />
      </div>

      {/* Per-employee sales report (owner / shift manager) */}
      {canViewStaff && (
        <div className="bg-white rounded-2xl border border-slate-200 overflow-hidden">
          <div className="p-5 border-b border-slate-100 flex flex-wrap items-center justify-between gap-3">
            <div>
              <h3 className="font-bold text-slate-900">{lang === 'ar' ? 'تقرير مبيعات الموظفين' : 'Employee Sales Report'}</h3>
              <p className="text-xs text-slate-500">
                {lang === 'ar' ? 'فواتير وصافي مبيعات وخصومات ومرتجعات كل موظف في الفترة' : 'Invoices, net sales, discounts and refunds per employee for the period'}
              </p>
            </div>
            <div className="flex items-center gap-2 text-xs">
              <input type="date" aria-label={lang === 'ar' ? 'من تاريخ' : 'From date'} value={empFrom} onChange={(e) => setEmpFrom(e.target.value)} className="px-2.5 py-1.5 rounded-lg border border-slate-200" />
              <span className="text-slate-400">→</span>
              <input type="date" aria-label={lang === 'ar' ? 'إلى تاريخ' : 'To date'} value={empTo} onChange={(e) => setEmpTo(e.target.value)} className="px-2.5 py-1.5 rounded-lg border border-slate-200" />
            </div>
            {empRangeBad && <p role="alert" data-testid="emp-range-error" className="basis-full text-xs font-bold text-rose-700">{rangeMsg}</p>}
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="bg-slate-50 text-xs text-slate-500 uppercase">
                <tr>
                  <th scope="col" className="px-4 py-3 text-start">{lang === 'ar' ? 'الموظف' : 'Employee'}</th>
                  <th scope="col" className="px-4 py-3 text-end">{lang === 'ar' ? 'الفواتير' : 'Invoices'}</th>
                  <th scope="col" className="px-4 py-3 text-end">{lang === 'ar' ? 'متوسط الفاتورة' : 'Avg invoice'}</th>
                  <th scope="col" className="px-4 py-3 text-end">{lang === 'ar' ? 'الخصومات' : 'Discounts'}</th>
                  <th scope="col" className="px-4 py-3 text-end">{lang === 'ar' ? 'المرتجعات' : 'Refunds'}</th>
                  <th scope="col" className="px-4 py-3 text-end">{lang === 'ar' ? 'صافي المبيعات' : 'Net sales'}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {(empData?.employees || []).map((e: any) => (
                  <tr key={e.user_id} className="hover:bg-slate-50/70">
                    <td className="px-4 py-3">
                      <div className="font-bold text-slate-900">{pick(e.name_en, e.name_ar)}</div>
                      <div className="text-[11px] text-slate-500 uppercase">{t(`role_${e.role}`)}</div>
                    </td>
                    <td className="px-4 py-3 text-end text-xs font-bold text-slate-700">{formatNum(e.transactions, lang)}</td>
                    <td className="px-4 py-3 text-end text-xs font-semibold text-slate-600 whitespace-nowrap">{money(e.avg_ticket)}</td>
                    <td className="px-4 py-3 text-end text-xs font-semibold text-amber-700 whitespace-nowrap">{money(e.discounts)}</td>
                    <td className="px-4 py-3 text-end text-xs font-semibold text-rose-700">
                      {formatNum(e.refunds_count, lang)} ({money(e.refunds_total)})
                    </td>
                    <td className="px-4 py-3 text-end font-bold text-teal-700 whitespace-nowrap">{money(e.total)}</td>
                  </tr>
                ))}
                {(!empData?.employees || empData.employees.length === 0) && (
                  <tr><td colSpan={6} className="px-4 py-6 text-center text-xs text-slate-500">{lang === 'ar' ? 'لا توجد مبيعات في الفترة دي' : 'No sales in this period.'}</td></tr>
                )}
              </tbody>
              {empData?.employees?.length > 0 && (
                <tfoot className="bg-slate-50 text-xs font-bold">
                  <tr>
                    <td className="px-4 py-3">{lang === 'ar' ? 'الإجمالي' : 'Total'}</td>
                    <td className="px-4 py-3 text-end">{formatNum(empData.totals.transactions, lang)}</td>
                    <td className="px-4 py-3 text-end"></td>
                    <td className="px-4 py-3 text-end text-amber-700">{money(empData.totals.discounts)}</td>
                    <td className="px-4 py-3 text-end text-rose-700">{formatNum(empData.totals.refunds_count, lang)} ({money(empData.totals.refunds_total)})</td>
                    <td className="px-4 py-3 text-end text-teal-700">{money(empData.totals.total)}</td>
                  </tr>
                </tfoot>
              )}
            </table>
          </div>
        </div>
      )}

      {/* The monthly return itself (#2077): the paper that goes to the tax authority, above the per-item
          classification that feeds it - the owner reads what he files first, then fixes what it rests on. */}
      <VatReturnPanel />

      {/* Which items are sold VAT-free (#1683): owner only, one decision per item */}
      {isOwner && <VatTreatmentPanel branchId={selectedBranchId} />}

      {/* Top Profit & Employee Performance */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        {sum.total_profit !== undefined && <div className="bg-white rounded-2xl border border-slate-200 p-5">
          <h3 className="font-bold text-slate-900 mb-3">{lang === 'ar' ? 'الأصناف الأعلى ربحية' : 'Highest-Profit Medicines'}</h3>
          <div className="space-y-2">
            {(data?.highest_profit || []).map((m: any) => (
              <div key={m.medicine_id} className="flex justify-between items-center p-2.5 rounded-xl bg-slate-50 text-xs">
                <div>
                  <div className="font-bold text-slate-900">{pick(m.name_en, m.name_ar)}</div>
                  <div className="text-slate-500">{formatNum(m.units_sold, lang)} {m.unit === 'tablet' ? (lang === 'ar' ? 'قرص' : 'tablets') : (lang === 'ar' ? 'علبة' : 'boxes')} • {lang === 'ar' ? 'الإيراد:' : 'Rev:'} {money(m.revenue)}</div>
                </div>
                <div className="font-extrabold text-emerald-700">{money(m.profit)}</div>
              </div>
            ))}
          </div>
        </div>}

        <div className="bg-white rounded-2xl border border-slate-200 p-5">
          <h3 className="font-bold text-slate-900 mb-3">{lang === 'ar' ? 'أداء الموظفين في المبيعات' : 'Employee Sales Performance'}</h3>
          <div className="space-y-2">
            {(data?.employee_performance || []).map((e: any, idx: number) => (
              <div key={idx} className="flex justify-between items-center p-2.5 rounded-xl bg-slate-50 text-xs">
                <div>
                  <div className="font-bold text-slate-900">{pick(e.name_en, e.name_ar)}</div>
                  <div className="text-slate-500 uppercase">{t(`role_${e.role}`)} • {formatNum(e.transactions, lang)} {lang === 'ar' ? 'فاتورة' : 'invoices'}</div>
                </div>
                <div className="font-extrabold text-teal-700">{money(e.revenue)}</div>
              </div>
            ))}
          </div>
        </div>
      </div>

    </div>
  );
};
