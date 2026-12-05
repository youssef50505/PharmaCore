import React, { useEffect, useRef, useState } from 'react';
import { apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { formatDate, formatNum } from '@/shared/i18n/i18n';

/** Applied stock counts (newest first) with the variance report of each: system quantity, counted, difference. */
export const StocktakeHistory: React.FC<{ refreshKey: number; branchId?: number | null }> = ({ refreshKey, branchId }) => {
  const { lang, pick, money } = useApp();
  const [rows, setRows] = useState<any[]>([]);
  const [open, setOpen] = useState<number | null>(null);
  const [detail, setDetail] = useState<any>(null);
  const wanted = useRef<number | null>(null); // the count the user opened last: a slower earlier answer must not replace it

  useEffect(() => {
    let live = true;
    const q = branchId ? `&branch_id=${branchId}` : '';
    apiRequest<any[]>(`/api/inventory/stocktakes?limit=10${q}`).then((r) => { if (live) setRows(r); }).catch(() => { if (live) setRows([]); });
    return () => { live = false; };
  }, [refreshKey, branchId]);

  const toggle = async (id: number) => {
    if (open === id) { wanted.current = null; setOpen(null); setDetail(null); return; }
    wanted.current = id;
    setOpen(id);
    setDetail(null);
    try {
      const d = await apiRequest<any>(`/api/inventory/stocktakes/${id}`);
      if (wanted.current === id) setDetail(d);
    } catch { if (wanted.current === id) setDetail(null); }
  };

  if (rows.length === 0) return null;
  const sign = (n: number) => (n > 0 ? `+${formatNum(n, lang)}` : formatNum(n, lang));
  return (
    <div className="border-t border-slate-100 p-4">
      <h4 className="font-bold text-xs mb-2">{pick('Previous counts', 'عمليات الجرد السابقة')}</h4>
      <div className="space-y-1.5">
        {rows.map((s) => (
          <div key={s.id} className="rounded-xl bg-slate-50 text-xs">
            <button type="button" onClick={() => toggle(s.id)} className="w-full flex flex-wrap items-center justify-between gap-2 p-2.5 cursor-pointer text-start">
              <span className="font-bold">#{formatNum(s.id, lang)} · {s.created_at ? formatDate(s.created_at, lang) : ''}</span>
              <span className="text-slate-500">{pick(s.created_by_en, s.created_by_ar)}</span>
              <span>{pick('Counted', 'المعدود')}: {formatNum(s.lines_counted, lang)} · {pick('Differences', 'فروقات')}: {formatNum(s.lines_with_variance, lang)}</span>
              <span className={`font-bold ${s.variance_units < 0 ? 'text-rose-600' : s.variance_units > 0 ? 'text-emerald-700' : 'text-slate-500'}`}>
                {sign(s.variance_units)}{s.variance_value !== undefined ? ` · ${money(s.variance_value)}` : ''}
              </span>
            </button>
            {open === s.id && (
              <div className="px-2.5 pb-2.5 overflow-x-auto">
                {!detail ? <div className="text-slate-400 p-2">…</div> : (
                  <table className="w-full">
                    <thead className="text-slate-500">
                      <tr>
                        <th className="py-1 text-start">{pick('Medicine & Batch', 'الدواء والتشغيلة')}</th>
                        <th className="py-1 text-center">{pick('System', 'النظام')}</th>
                        <th className="py-1 text-center">{pick('Counted', 'المعدود')}</th>
                        <th className="py-1 text-center">{pick('Variance', 'الفرق')}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {detail.lines.map((l: any) => (
                        <tr key={l.batch_id} className="border-t border-slate-200">
                          <td className="py-1">{pick(l.medicine_name_en, l.medicine_name_ar)} <span className="font-mono text-slate-400">{l.batch_number}</span></td>
                          <td className="py-1 text-center">{formatNum(l.system_quantity, lang)}{(l.system_loose_units || 0) > 0 && <span className="block text-slate-400">{formatNum(l.system_loose_units, lang)} {pick('tablets', 'أقراص')}</span>}</td>
                          <td className="py-1 text-center">{formatNum(l.counted_quantity, lang)}{(l.counted_loose_units || 0) > 0 && <span className="block text-slate-400">{formatNum(l.counted_loose_units, lang)} {pick('tablets', 'أقراص')}</span>}</td>
                          <td className={`py-1 text-center font-bold ${(l.variance === 0 && !l.variance_loose_units) ? 'text-slate-400' : (l.variance < 0 || (l.variance_loose_units || 0) < 0) ? 'text-rose-600' : 'text-emerald-700'}`}>{(l.variance === 0 && !l.variance_loose_units) ? '-' : sign(l.variance)}
                            {(l.variance_loose_units || 0) !== 0 && <span className="block text-slate-400 font-normal">{sign(l.variance_loose_units)} {pick('tablets', 'أقراص')}</span>}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </div>
            )}
          </div>
        ))}
      </div>
    </div>
  );
};
