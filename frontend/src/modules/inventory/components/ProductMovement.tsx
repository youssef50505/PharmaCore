import React, { useEffect, useState } from 'react';
import { apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { formatNum } from '@/shared/i18n/i18n';
import { AR_DAYS, arCountPhrase } from '@/shared/i18n/arabicCount';

import { hasAnyRole } from '@/shared/lib/roles';
/** Best sellers and slow movers for the last N days. Read only. */
export const ProductMovement: React.FC = () => {
  const { user, lang, money, selectedBranchId, notify } = useApp();
  const ar = lang === 'ar';
  const [days, setDays] = useState(30);
  const [d, setD] = useState<any>(null);
  const allowed = hasAnyRole(user?.role, ['admin', 'pharmacist', 'inventory_manager']);

  useEffect(() => {
    if (!allowed) return;
    const qs = new URLSearchParams({ days: String(days), limit: '10' });
    if (selectedBranchId) qs.set('branch_id', String(selectedBranchId));
    let stale = false;
    apiRequest(`/api/reports/product-movement?${qs.toString()}`)
      .then((r) => { if (!stale) setD(r); })
      .catch((e) => { if (!stale) notify(e.message, 'error'); });
    return () => { stale = true; };
  }, [allowed, days, selectedBranchId]);

  if (!allowed || !d) return null;
  const nm = (r: any) => (ar ? r.name_ar || r.name_en : r.name_en);
  const showCost = d.slow_stock_cost_value !== undefined;
  const th = 'px-4 py-3 text-start';

  return (
    <section className="grid grid-cols-1 xl:grid-cols-2 gap-6" aria-label={ar ? 'حركة الأصناف' : 'Product movement'}>
      <div className="bg-white rounded-2xl border border-slate-200 overflow-hidden">
        <div className="p-5 border-b border-slate-100 flex flex-wrap items-center justify-between gap-3">
          <div>
            <h3 className="font-bold text-slate-900">{ar ? 'الأكثر مبيعا' : 'Top sellers'}</h3>
            <p className="text-xs text-slate-500">{ar ? 'حسب الإيراد في الفترة' : 'By revenue in the period'}</p>
          </div>
          <div className="inline-flex rounded-xl bg-slate-100 p-1">
            {[7, 30, 90].map((n) => (
              <button key={n} onClick={() => setDays(n)} className={`px-3 py-1 rounded-lg text-xs font-bold cursor-pointer ${days === n ? 'bg-teal-700 text-white' : 'text-slate-600'}`}>
                {ar ? arCountPhrase(n, AR_DAYS, (v) => formatNum(v, lang)) : `${n}d`}
              </button>
            ))}
          </div>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="bg-slate-50 text-slate-500 text-xs">
              <tr>
                <th scope="col" className={th}>{ar ? 'الصنف' : 'Medicine'}</th>
                <th scope="col" className="px-4 py-3 text-end">{ar ? 'علب' : 'Boxes'}</th>
                <th scope="col" className="px-4 py-3 text-end">{ar ? 'الإيراد' : 'Revenue'}</th>
                {showCost && <th scope="col" className="px-4 py-3 text-end">{ar ? 'الربح' : 'Profit'}</th>}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {d.top.length === 0 && <tr><td colSpan={4} className="px-4 py-6 text-center text-slate-400">{ar ? 'لا توجد مبيعات في الفترة دي' : 'No sales in this period'}</td></tr>}
              {d.top.map((r: any) => (
                <tr key={r.medicine_id}>
                  <td className="px-4 py-2.5 font-bold text-slate-800">{nm(r)}</td>
                  <td className="px-4 py-2.5 text-end">{formatNum(r.boxes_sold, lang)}{r.loose_units_sold ? ` + ${formatNum(r.loose_units_sold, lang)}` : ''}</td>
                  <td className="px-4 py-2.5 text-end text-teal-700">{money(r.revenue)}</td>
                  {showCost && <td className="px-4 py-2.5 text-end text-indigo-700">{money(r.profit)}</td>}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <div className="bg-white rounded-2xl border border-slate-200 overflow-hidden">
        <div className="p-5 border-b border-slate-100">
          <h3 className="font-bold text-slate-900">{ar ? 'بطيء الحركة' : 'Slow movers'}</h3>
          <p className="text-xs text-slate-500">
            {ar ? `أصناف في المخزون ومبيعتش في آخر ${arCountPhrase(d.days, AR_DAYS, (n) => formatNum(n, lang))} (${formatNum(d.slow_total, lang)})` : `Stocked products with no sales in the last ${d.days} days (${d.slow_total})`}
            {showCost && ` | ${ar ? 'قيمة المخزون الراكد بالتكلفة' : 'Tied-up stock at cost'}: ${money(d.slow_stock_cost_value)}`}
          </p>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="bg-slate-50 text-slate-500 text-xs">
              <tr>
                <th scope="col" className={th}>{ar ? 'الصنف' : 'Medicine'}</th>
                <th scope="col" className="px-4 py-3 text-end">{ar ? 'المخزون' : 'Stock'}</th>
                <th scope="col" className="px-4 py-3 text-end">{ar ? 'آخر بيع' : 'Last sale'}</th>
                {showCost && <th scope="col" className="px-4 py-3 text-end">{ar ? 'التكلفة' : 'Cost'}</th>}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {d.slow.length === 0 && <tr><td colSpan={4} className="px-4 py-6 text-center text-slate-400">{ar ? 'كل الأصناف المتاحة بتتباع' : 'Every stocked product sold'}</td></tr>}
              {d.slow.map((r: any) => (
                <tr key={r.medicine_id}>
                  <td className="px-4 py-2.5 font-bold text-slate-800">{nm(r)}</td>
                  <td className="px-4 py-2.5 text-end">{formatNum(r.stock_boxes, lang)}</td>
                  <td className="px-4 py-2.5 text-end text-slate-600">{r.days_since_last_sale === null ? (ar ? 'ما اتباعش' : 'never sold') : (ar ? `من ${arCountPhrase(r.days_since_last_sale, AR_DAYS, (n) => formatNum(n, lang))}` : `${r.days_since_last_sale}d ago`)}</td>
                  {showCost && <td className="px-4 py-2.5 text-end text-amber-700">{money(r.stock_cost_value)}</td>}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </section>
  );
};
