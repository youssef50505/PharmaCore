import React, { useEffect, useState } from 'react';
import { apiRequest } from '@/shared/api/api';
import { formatNum, formatPct } from '@/shared/i18n/i18n';
import { useApp } from '@/shared/state/AppContext';

interface Row {
  batch_id: number; medicine_name_en: string; medicine_name_ar: string; batch_number: string; expiry_date: string; days_left: number;
  quantity: number; avg_daily_sales: number; units_at_risk: number; selling_price: number; suggested_discount_pct: number; suggested_price: number;
}

/** Batches that will not sell out before they expire, with the discount the API suggests. Read only. */
export const ExpiryDiscountsPanel: React.FC = () => {
  const { pick, money, selectedBranchId, lang } = useApp();
  const [days, setDays] = useState(90);
  const [rows, setRows] = useState<Row[] | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let alive = true;
    setFailed(false);
    const qs = `days=${days}${selectedBranchId ? `&branch_id=${selectedBranchId}` : ''}`;
    apiRequest<{ rows?: Row[] }>(`/api/inventory/expiry-discounts?${qs}`)
      .then((r) => { if (alive) setRows(Array.isArray(r?.rows) ? r.rows : []); })
      .catch(() => { if (alive) setFailed(true); });
    return () => { alive = false; };
  }, [days, selectedBranchId]);

  const th = 'px-3 py-2.5 text-start text-xs font-bold text-slate-500 whitespace-nowrap';
  const td = 'px-3 py-2.5 text-xs tabular-nums';
  return (
    <section aria-label={pick('Expiry discounts', 'خصومات قرب الانتهاء')} className="space-y-3">
      <div className="flex items-center justify-between gap-3">
        <h2 className="text-sm font-extrabold text-slate-800">{pick('Suggested expiry discounts', 'خصومات مقترحة لقرب الانتهاء')}</h2>
        <label className="text-xs text-slate-600 flex items-center gap-2">{pick('Look ahead', 'المدى')}
          <select value={days} onChange={(e) => setDays(Number(e.target.value))} className="px-2 py-1.5 rounded-lg border border-slate-200 bg-white text-xs">
            {[30, 60, 90, 180].map((d) => <option key={d} value={d}>{formatNum(d, lang)} {pick('days', 'يوم')}</option>)}
          </select>
        </label>
      </div>
      {failed ? <p className="text-xs text-rose-600">{pick('Could not load the suggestions.', 'مقدرناش نحمل الاقتراحات.')}</p> : rows === null ? null : rows.length === 0 ? (
        <p className="text-xs text-slate-500 p-4 text-center">{pick('Nothing is at risk of expiring unsold in this window.', 'مفيش حاجة هتنتهي من غير بيع في المدة دي.')}</p>
      ) : (
        <div className="bg-white rounded-2xl border border-slate-200 overflow-x-auto">
          <table className="w-full">
            <thead className="bg-slate-50"><tr>
              <th className={th}>{pick('Medicine', 'الدواء')}</th><th className={th}>{pick('Batch #', 'رقم التشغيلة')}</th><th className={th}>{pick('Days left', 'الأيام المتبقية')}</th>
              <th className={th}>{pick('Qty', 'الكمية')}</th><th className={th}>{pick('Sells per day', 'بيع يومي')}</th><th className={th}>{pick('Units at risk', 'وحدات في خطر')}</th>
              <th className={th}>{pick('Price', 'السعر')}</th><th className={th}>{pick('Discount', 'الخصم')}</th><th className={th}>{pick('Suggested price', 'السعر المقترح')}</th>
            </tr></thead>
            <tbody className="divide-y divide-slate-100">
              {rows.map((r) => (
                <tr key={r.batch_id}>
                  <td className="px-3 py-2.5 text-xs font-medium">{pick(r.medicine_name_en, r.medicine_name_ar)}</td>
                  <td className={`${td} font-mono`}>{r.batch_number}</td>
                  <td className={td}>{formatNum(r.days_left, lang)}</td>
                  <td className={td}>{formatNum(r.quantity, lang)}</td>
                  <td className={td}>{formatNum(r.avg_daily_sales, lang, 2)}</td>
                  <td className={`${td} font-bold text-amber-700`}>{formatNum(r.units_at_risk, lang)}</td>
                  <td className={td}>{money(r.selling_price)}</td>
                  <td className={`${td} font-bold`}><bdi dir="ltr">{formatPct(r.suggested_discount_pct, lang)}</bdi></td>
                  <td className={`${td} font-bold text-emerald-700`}>{money(r.suggested_price)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
};
