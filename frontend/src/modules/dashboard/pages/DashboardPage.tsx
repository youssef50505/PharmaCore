import React, { useEffect, useState } from 'react';
import { formatDate, formatNum } from '@/shared/i18n/i18n';
import { formatHoursMin, formatTime } from '@/shared/i18n/dateFormat';
import {
  TrendingUp,
  DollarSign,
  Receipt,
  Pill,
  AlertTriangle,
  CalendarX2,
  ClipboardList,
  Boxes,
  ArrowUpRight,
} from 'lucide-react';
import {
  AreaChart,
  Area,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ResponsiveContainer,
} from 'recharts';
import { apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { OwnerKpiPanel } from '@/modules/dashboard/components/OwnerKpiPanel';
import { LoadError } from '@/shared/ui/LoadError';
import { FirstStepsChecklist } from '@/modules/dashboard/components/FirstStepsChecklist';

export const DashboardPage: React.FC = () => {
  const { user, lang, t, pick, money, selectedBranchId, setPage } = useApp();
  const role = user?.role || '';
  const [period, setPeriod] = useState<'daily' | 'weekly' | 'monthly'>('daily');
  const [data, setData] = useState<any>(null);
  const [hoursData, setHoursData] = useState<any>(null);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState('');
  const [tick, setTick] = useState(0);

  useEffect(() => {
    let active = true;
    const load = async () => {
      setLoading(true);
      setErr('');
      try {
        if (role === 'delivery') {
          const res = await apiRequest('/api/attendance/me');
          if (active) setHoursData(res);
        } else {
          const qs = new URLSearchParams({ period });
          if (selectedBranchId) qs.set('branch_id', String(selectedBranchId));
          const res = await apiRequest(`/api/dashboard/summary?${qs.toString()}`);
          if (active) setData(res);
        }
      } catch (e: any) {
        if (active) setErr(e?.message || 'load failed');
      } finally {
        if (active) setLoading(false);
      }
    };
    load();
    return () => {
      active = false;
    };
  }, [period, selectedBranchId, role, tick]);

  if (loading && !data) {
    return (
      <div className="grid grid-cols-1 md:grid-cols-4 gap-4">
        {[...Array(8)].map((_, i) => (
          <div key={i} className="h-28 rounded-2xl bg-white border border-slate-200 animate-pulse" />
        ))}
      </div>
    );
  }

  const retry = () => { setErr(''); setTick((t) => t + 1); };
  if (err && !data && !hoursData) {
    return <LoadError onRetry={retry} />;
  }
  // A refresh failed while older numbers are on screen: say so, so they are not mistaken for the new period's.
  const refreshError = err ? <LoadError onRetry={retry} /> : null;

  const kpis = data?.kpis || {};
  const pmLabel = (pm: string) => {
    if (lang !== 'ar') return pm;
    const map: Record<string, string> = {
      cash: 'نقدي',
      card: 'بطاقة',
      instapay: 'إنستا باي',
      wallet: 'محفظة',
      credit: 'آجل',
    };
    return map[pm] || pm;
  };


  // Delivery dashboard: his own working hours.
  if (role === 'delivery') {
    const h = hoursData || {};
    return (
      <div className="space-y-6">
        {refreshError}
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
          <div className="bg-white rounded-2xl border border-slate-200 p-5">
            <div className="text-xs font-semibold text-slate-500 mb-2">{t('myHoursThisMonth')}</div>
            <div className="text-2xl font-extrabold text-slate-900">{formatHoursMin(h.total_hours, lang)}</div>
          </div>
          <div className="bg-white rounded-2xl border border-slate-200 p-5">
            <div className="text-xs font-semibold text-slate-500 mb-2">{t('daysWorked')}</div>
            <div className="text-2xl font-extrabold text-slate-900">{formatNum(h.days_worked, lang)}</div>
          </div>
          <div className={`rounded-2xl border p-5 ${h.checked_in_now ? 'border-emerald-200 bg-emerald-50/70' : 'border-slate-200 bg-white'}`}>
            <div className="text-xs font-semibold text-slate-500 mb-2">{t('myAttendance')}</div>
            <div className={`text-lg font-extrabold ${h.checked_in_now ? 'text-emerald-700' : 'text-slate-500'}`}>
              {h.checked_in_now ? t('checkedInNow') : t('notCheckedIn')}
            </div>
          </div>
        </div>
        <div className="bg-white rounded-2xl border border-slate-200 overflow-hidden">
          <div className="p-5 border-b border-slate-100 flex items-center justify-between">
            <h3 className="font-bold text-slate-900">{t('myAttendance')}</h3>
            <button onClick={() => setPage('hours')} className="text-xs font-semibold text-teal-700 hover:underline cursor-pointer">
              {t('openMyHours')}
            </button>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="bg-slate-50 text-xs text-slate-500 uppercase">
                <tr>
                  <th className="px-4 py-3 text-start">{t('date')}</th>
                  <th className="px-4 py-3 text-start">{t('inCol')}</th>
                  <th className="px-4 py-3 text-start">{t('outCol')}</th>
                  <th className="px-4 py-3 text-end">{t('hoursCol')}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {(h.records || []).map((r: any) => (
                  <tr key={r.id} className="hover:bg-slate-50/70">
                    <td className="px-4 py-3 text-xs font-medium text-slate-700">{formatDate(r.work_date, lang)}</td>
                    <td className="px-4 py-3 font-mono text-xs">{formatTime(r.check_in, lang)}</td>
                    <td className="px-4 py-3 font-mono text-xs">{r.open ? t('checkedInNow') : formatTime(r.check_out, lang)}</td>
                    <td className="px-4 py-3 text-end font-bold">{formatHoursMin(r.hours, lang)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </div>
    );
  }

  // Counter roles (pharmacist / assistant / cashier): their own sales only.
  if (data?.role_view === 'sales') {
    const kpis = data?.kpis || {};
    return (
      <div className="space-y-6">
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
          <button onClick={() => setPage('pos')} className="bg-white rounded-2xl border border-slate-200 p-5 text-start hover:border-teal-400 hover:shadow-md transition cursor-pointer">
            <div className="flex items-center justify-between mb-3">
              <span className="text-xs font-semibold text-slate-500">{t('mySalesToday')}</span>
              <div className="w-9 h-9 rounded-xl flex items-center justify-center bg-teal-50 text-teal-700"><DollarSign className="w-4 h-4" /></div>
            </div>
            <div className="text-2xl font-extrabold text-slate-900"><span dir="ltr" className="inline-block">{money(kpis.total_sales_today)}</span></div>
          </button>
          <button onClick={() => setPage('pos')} className="bg-white rounded-2xl border border-slate-200 p-5 text-start hover:border-teal-400 hover:shadow-md transition cursor-pointer">
            <div className="flex items-center justify-between mb-3">
              <span className="text-xs font-semibold text-slate-500">{t('myTransactionsToday')}</span>
              <div className="w-9 h-9 rounded-xl flex items-center justify-center bg-sky-50 text-sky-700"><Receipt className="w-4 h-4" /></div>
            </div>
            <div className="text-2xl font-extrabold text-slate-900">{formatNum(Math.max(0, kpis.transactions_today), lang)}</div>
          </button>
        </div>

        <div className="bg-white rounded-2xl border border-slate-200 p-5">
          <div className="flex flex-wrap items-center justify-between gap-3 mb-4">
            <h3 className="font-bold text-slate-900">{t('mySalesOverview')}</h3>
            <div className="inline-flex rounded-xl bg-slate-100 p-1">
              {(['daily', 'weekly', 'monthly'] as const).map((p) => (
                <button
                  key={p}
                  onClick={() => setPeriod(p)}
                  className={`px-3 py-1.5 rounded-lg text-xs font-semibold transition cursor-pointer ${
                    period === p ? 'bg-white text-teal-700 shadow-sm' : 'text-slate-600 hover:text-slate-900'
                  }`}
                >
                  {t(p)}
                </button>
              ))}
            </div>
          </div>
          <div className="h-64 w-full" dir="ltr">
            <ResponsiveContainer width="100%" height="100%">
              <AreaChart data={data?.sales_chart || []}>
                <defs>
                  <linearGradient id="salesFill" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="5%" stopColor="#0d9488" stopOpacity={0.28} />
                    <stop offset="95%" stopColor="#0d9488" stopOpacity={0} />
                  </linearGradient>
                </defs>
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis dataKey="label" tick={{ fontSize: 11, fill: '#64748b' }} />
                <YAxis tick={{ fontSize: 11, fill: '#64748b' }} />
                <Tooltip />
                <Area type="monotone" dataKey="sales" name="Sales (EGP)" stroke="#0d9488" strokeWidth={2.5} fill="url(#salesFill)" />
              </AreaChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="bg-white rounded-2xl border border-slate-200 overflow-hidden">
          <div className="p-5 border-b border-slate-100 flex items-center justify-between">
            <h3 className="font-bold text-slate-900">{t('myRecentSales')}</h3>
            <button onClick={() => setPage('pos')} className="text-xs font-semibold text-teal-700 hover:underline cursor-pointer">
              {lang === 'ar' ? 'فتح الكاشير' : 'Open POS'}
            </button>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="bg-slate-50 text-xs text-slate-500 uppercase">
                <tr>
                  <th className="px-4 py-3 text-start">{lang === 'ar' ? 'الفاتورة' : 'Invoice'}</th>
                  <th className="px-4 py-3 text-start">{lang === 'ar' ? 'العميل' : 'Customer'}</th>
                  <th className="px-4 py-3 text-start">{lang === 'ar' ? 'الدفع' : 'Method'}</th>
                  <th className="px-4 py-3 text-end">{lang === 'ar' ? 'الإجمالي' : 'Total'}</th>
                  <th className="px-4 py-3 text-end">{t('date')}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {(data?.recent_transactions || []).map((tx: any) => (
                  <tr key={tx.id} className="hover:bg-slate-50/70">
                    <td className="px-4 py-3 font-mono text-xs font-bold text-teal-700">{tx.invoice_number}</td>
                    <td className="px-4 py-3 text-xs font-medium text-slate-700">{pick(tx.customer_name, tx.customer_name_ar)}</td>
                    <td className="px-4 py-3">
                      <span className="px-2 py-0.5 rounded-full text-[11px] font-semibold bg-slate-100 text-slate-700 uppercase">{pmLabel(tx.payment_method)}</span>
                    </td>
                    <td className="px-4 py-3 text-end font-bold text-slate-900">{money(tx.total_amount)}</td>
                    <td className="px-4 py-3 text-end text-xs text-slate-500">{formatDate(tx.created_at, lang)}</td>
                  </tr>
                ))}
                {(!data?.recent_transactions || data.recent_transactions.length === 0) && (
                  <tr><td colSpan={5} className="px-4 py-6 text-center text-xs text-slate-400">{t('noSalesYet')}</td></tr>
                )}
              </tbody>
            </table>
          </div>
        </div>
      </div>
    );
  }

  const primaryCards = [
    {
      label: t('salesToday'),
      value: money(kpis.total_sales_today),
      icon: DollarSign,
      accent: 'bg-teal-50 text-teal-700',
      onClick: () => setPage('pos'),
    },
    ...(kpis.total_profit_today === undefined
      ? []
      : [{
          label: t('profitToday'),
          value: money(kpis.total_profit_today),
          icon: TrendingUp,
          accent: 'bg-emerald-50 text-emerald-700',
          onClick: () => setPage('finance'),
        }]),
    {
      label: t('transactionsToday'),
      value: formatNum(Math.max(0, kpis.transactions_today), lang),
      icon: Receipt,
      accent: 'bg-sky-50 text-sky-700',
      onClick: () => setPage('pos'),
    },
    {
      label: t('medicinesInStock'),
      value: `${formatNum(kpis.total_medicines, lang)} / ${formatNum(kpis.total_stock_units, lang)}`,
      icon: Pill,
      accent: 'bg-indigo-50 text-indigo-700',
      onClick: () => setPage('medicines'),
    },
  ];

  const alertCards = [
    {
      label: t('lowStockAlerts'),
      value: formatNum(kpis.low_stock_count, lang),
      icon: AlertTriangle,
      tone: 'border-amber-200 bg-amber-50/70 text-amber-800',
      onClick: () => setPage('inventory'),
    },
    {
      label: t('expiredNearExpiry'),
      value: `${formatNum(kpis.expired_batches_count, lang)} / ${formatNum(kpis.near_expiry_batches_count, lang)}`,
      icon: CalendarX2,
      tone: 'border-rose-200 bg-rose-50/70 text-rose-800',
      onClick: () => setPage('expirations'),
    },
    {
      label: t('pendingOrders'),
      value: formatNum(kpis.pending_orders, lang),
      icon: ClipboardList,
      tone: 'border-blue-200 bg-blue-50/70 text-blue-800',
      onClick: () => setPage('suppliers'),
    },
    ...(kpis.inventory_value_cost === undefined
      ? []
      : [{
          label: t('inventoryValuation'),
          value: money(kpis.inventory_value_cost),
          icon: Boxes,
          tone: 'border-slate-200 bg-white text-slate-800',
          onClick: () => setPage('inventory'),
        }]),
  ];

  return (
    <div className="space-y-6">
      {refreshError}
      {role === 'admin' && <FirstStepsChecklist totalMedicines={data ? kpis.total_medicines ?? 0 : undefined} />}
      {role === 'admin' && <OwnerKpiPanel low={kpis.low_stock_count ?? null} />}
      {/* KPI Row 1 */}
      <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-4">
        {primaryCards.map((card) => {
          const Icon = card.icon;
          return (
            <button
              key={card.label}
              onClick={card.onClick}
              className="bg-white rounded-2xl border border-slate-200 p-5 text-start hover:border-teal-400 hover:shadow-md transition cursor-pointer group"
            >
              <div className="flex items-center justify-between mb-3">
                <span className="text-xs font-semibold text-slate-500">{card.label}</span>
                <div className={`w-9 h-9 rounded-xl flex items-center justify-center ${card.accent}`}>
                  <Icon className="w-4 h-4" />
                </div>
              </div>
              <div className="text-2xl font-extrabold text-slate-900 flex items-center justify-between">
                <span dir="ltr" className="inline-block">{card.value}</span>
                <ArrowUpRight className="w-4 h-4 text-slate-300 group-hover:text-teal-600 transition" />
              </div>
            </button>
          );
        })}
      </div>

      {/* Alert & Operational Strip */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
        {alertCards.map((card) => {
          const Icon = card.icon;
          return (
            <button
              key={card.label}
              onClick={card.onClick}
              className={`rounded-2xl border p-4 text-start transition hover:shadow-sm cursor-pointer ${card.tone}`}
            >
              <div className="flex items-center justify-between mb-1.5">
                <span className="text-xs font-semibold opacity-80">{card.label}</span>
                <Icon className="w-4 h-4 opacity-80" />
              </div>
              <div className="text-xl font-extrabold">
                <span dir="ltr" className="inline-block">{card.value}</span>
              </div>
            </button>
          );
        })}
      </div>

      {/* Shift results for the shift manager (cash drawer figures stay owner-only) */}
      {data?.role_view === 'shift' && (
        <div className="bg-white rounded-2xl border border-slate-200 overflow-hidden">
          <div className="p-5 border-b border-slate-100 flex items-center justify-between">
            <h3 className="font-bold text-slate-900">{t('shiftResults')}</h3>
            <button onClick={() => setPage('shifts')} className="text-xs font-semibold text-teal-700 hover:underline cursor-pointer">
              {t('nav_shifts')}
            </button>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="bg-slate-50 text-xs text-slate-500 uppercase">
                <tr>
                  <th className="px-4 py-3 text-start">{t('date')}</th>
                  <th className="px-4 py-3 text-start">{t('openedByCol')}</th>
                  <th className="px-4 py-3 text-start">{lang === 'ar' ? 'الحالة' : 'Status'}</th>
                  <th className="px-4 py-3 text-end">{lang === 'ar' ? 'الفواتير' : 'Invoices'}</th>
                  <th className="px-4 py-3 text-end">{t('salesTotalCol')}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {(data?.shift_results || []).map((s: any) => (
                  <tr key={s.id} className="hover:bg-slate-50/70">
                    <td className="px-4 py-3 text-xs font-medium text-slate-700">
                      {s.opened_at ? formatDate(s.opened_at, lang, true) : '-'}
                    </td>
                    <td className="px-4 py-3 text-xs font-medium text-slate-700">{pick(s.opened_by_en, s.opened_by_ar)}</td>
                    <td className="px-4 py-3">
                      <span className={`px-2 py-0.5 rounded-full text-[11px] font-semibold ${s.status === 'open' ? 'bg-emerald-100 text-emerald-800' : 'bg-slate-100 text-slate-600'}`}>
                        {s.status === 'open' ? t('openNow') : t('closedState')}
                      </span>
                    </td>
                    <td className="px-4 py-3 text-end text-xs font-bold text-slate-700">{formatNum(s.transactions, lang)}</td>
                    <td className="px-4 py-3 text-end font-bold text-slate-900">{money(s.sales_total)}</td>
                  </tr>
                ))}
                {(!data?.shift_results || data.shift_results.length === 0) && (
                  <tr><td colSpan={5} className="px-4 py-6 text-center text-xs text-slate-400">{t('noShiftsYet')}</td></tr>
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Charts + Best Sellers */}
      <div className="grid grid-cols-1 xl:grid-cols-3 gap-6">
        <div className="xl:col-span-2 bg-white rounded-2xl border border-slate-200 p-5">
          <div className="flex flex-wrap items-center justify-between gap-3 mb-4">
            <div>
              <h3 className="font-bold text-slate-900">{t('salesOverview')}</h3>
              <p className="text-xs text-slate-500">
                {lang === 'ar' ? 'المبيعات مقابل صافي الربح الإجمالي (ج.م)' : 'Revenue vs Gross Profit (EGP)'}
              </p>
            </div>
            <div className="inline-flex rounded-xl bg-slate-100 p-1">
              {(['daily', 'weekly', 'monthly'] as const).map((p) => (
                <button
                  key={p}
                  onClick={() => setPeriod(p)}
                  className={`px-3 py-1.5 rounded-lg text-xs font-semibold transition cursor-pointer ${
                    period === p ? 'bg-white text-teal-700 shadow-sm' : 'text-slate-600 hover:text-slate-900'
                  }`}
                >
                  {t(p)}
                </button>
              ))}
            </div>
          </div>

          <div className="h-72 w-full" dir="ltr">
            <ResponsiveContainer width="100%" height="100%">
              <AreaChart data={data?.sales_chart || []}>
                <defs>
                  <linearGradient id="salesFill" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="5%" stopColor="#0d9488" stopOpacity={0.28} />
                    <stop offset="95%" stopColor="#0d9488" stopOpacity={0} />
                  </linearGradient>
                  <linearGradient id="profitFill" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="5%" stopColor="#10b981" stopOpacity={0.25} />
                    <stop offset="95%" stopColor="#10b981" stopOpacity={0} />
                  </linearGradient>
                </defs>
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis dataKey="label" tick={{ fontSize: 11, fill: '#64748b' }} />
                <YAxis tick={{ fontSize: 11, fill: '#64748b' }} />
                <Tooltip />
                <Area type="monotone" dataKey="sales" name="Sales (EGP)" stroke="#0d9488" strokeWidth={2.5} fill="url(#salesFill)" />
                {data?.sales_chart?.some((r: any) => r.profit !== undefined) && <Area type="monotone" dataKey="profit" name="Profit (EGP)" stroke="#10b981" strokeWidth={2} fill="url(#profitFill)" />}
              </AreaChart>
            </ResponsiveContainer>
          </div>
        </div>

        {/* Best Selling */}
        <div className="bg-white rounded-2xl border border-slate-200 p-5 flex flex-col">
          <div className="flex items-center justify-between mb-4">
            <h3 className="font-bold text-slate-900">{t('bestSelling')}</h3>
            <button onClick={() => setPage('reports')} className="text-xs font-semibold text-teal-700 hover:underline cursor-pointer">
              {lang === 'ar' ? 'كل التقارير' : 'View Reports'}
            </button>
          </div>
          <div className="space-y-3 flex-1">
            {(data?.best_sellers || []).map((item: any, idx: number) => (
              <div key={item.medicine_id} className="flex items-center justify-between gap-3 p-2.5 rounded-xl bg-slate-50">
                <div className="flex items-center gap-2.5 min-w-0">
                  <span className="w-6 h-6 rounded-lg bg-teal-700 text-white text-xs font-bold flex items-center justify-center shrink-0">
                    {idx + 1}
                  </span>
                  <div className="min-w-0">
                    <div className="text-xs font-bold text-slate-800 truncate">{pick(item.name_en, item.name_ar)}</div>
                    <div className="text-[11px] text-slate-500">
                      {item.units_sold} {lang === 'ar' ? (item.unit === 'tablet' ? 'قرص' : 'عبوة') : 'units sold'}
                    </div>
                  </div>
                </div>
                <div className="text-xs font-bold text-teal-700 shrink-0">{money(item.revenue)}</div>
              </div>
            ))}
          </div>
        </div>
      </div>

      {/* Bottom Tables: Recent Transactions + Low Stock & Alerts */}
      <div className="grid grid-cols-1 xl:grid-cols-3 gap-6">
        <div className="xl:col-span-2 bg-white rounded-2xl border border-slate-200 overflow-hidden">
          <div className="p-5 border-b border-slate-100 flex items-center justify-between">
            <h3 className="font-bold text-slate-900">{t('recentTransactions')}</h3>
            <button onClick={() => setPage('pos')} className="text-xs font-semibold text-teal-700 hover:underline cursor-pointer">
              {lang === 'ar' ? 'فتح الكاشير' : 'Open POS'}
            </button>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="bg-slate-50 text-xs text-slate-500 uppercase">
                <tr>
                  <th className="px-4 py-3 text-start">{lang === 'ar' ? 'الفاتورة' : 'Invoice'}</th>
                  <th className="px-4 py-3 text-start">{lang === 'ar' ? 'العميل' : 'Customer'}</th>
                  <th className="px-4 py-3 text-start">{lang === 'ar' ? 'الدفع' : 'Method'}</th>
                  <th className="px-4 py-3 text-end">{lang === 'ar' ? 'الإجمالي' : 'Total'}</th>
                  <th className="px-4 py-3 text-end">{t('date')}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {(data?.recent_transactions || []).map((tx: any) => (
                  <tr key={tx.id} className="hover:bg-slate-50/70">
                    <td className="px-4 py-3 font-mono text-xs font-bold text-teal-700">{tx.invoice_number}</td>
                    <td className="px-4 py-3 text-xs font-medium text-slate-700">
                      {pick(tx.customer_name, tx.customer_name_ar)}
                    </td>
                    <td className="px-4 py-3">
                      <span className="px-2 py-0.5 rounded-full text-[11px] font-semibold bg-slate-100 text-slate-700 uppercase">
                        {pmLabel(tx.payment_method)}
                      </span>
                    </td>
                    <td className="px-4 py-3 text-end font-bold text-slate-900">{money(tx.total_amount)}</td>
                    <td className="px-4 py-3 text-end text-xs text-slate-500">
                      {formatDate(tx.created_at, lang)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>

        {/* Low Stock & Critical Alerts */}
        <div className="bg-white rounded-2xl border border-slate-200 p-5 space-y-4">
          <div className="flex items-center justify-between">
            <h3 className="font-bold text-slate-900">{t('lowStockAlerts')}</h3>
            <button onClick={() => setPage('expirations')} className="text-xs font-semibold text-rose-600 hover:underline cursor-pointer">
              {lang === 'ar' ? 'الصلاحيات' : 'Expirations'}
            </button>
          </div>
          <div className="space-y-2.5">
            {(data?.low_stock_alerts || []).map((m: any) => (
              <div key={m.id} className="p-3 rounded-xl border border-amber-200 bg-amber-50/60 flex items-center justify-between gap-2">
                <div className="min-w-0">
                  <div className="text-xs font-bold text-slate-900 truncate">{pick(m.name_en, m.name_ar)}</div>
                  <div className="text-[11px] text-amber-800">
                    {lang === 'ar' ? `المتاح: ${m.available_quantity} | الحد الأدنى: ${m.min_stock}` : `Stock: ${m.available_quantity} / Min: ${m.min_stock}`}
                  </div>
                </div>
                <span className="px-2 py-1 rounded-lg bg-amber-200/80 text-amber-900 text-[11px] font-bold shrink-0">
                  {lang === 'ar' ? 'نقص' : 'LOW'}
                </span>
              </div>
            ))}
            {(!data?.low_stock_alerts || data.low_stock_alerts.length === 0) && (
              <p className="text-xs text-slate-500">{lang === 'ar' ? 'جميع الأصناف فوق الحد الأدنى.' : 'All medicines are above minimum stock.'}</p>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};
