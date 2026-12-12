import React, { useEffect, useState } from 'react';
import { useApp } from '@/shared/state/AppContext';
import { formatDate } from '@/shared/i18n/dateFormat';
import { fetchPriceHistory, HISTORY_FIELD_LABEL, labelOf, PriceHistoryRow } from '@/modules/catalog/lib/catalogImport';

const RULE_LABEL: Record<string, { en: string; ar: string }> = {
  file: { en: 'New price from the file', ar: 'سعر جديد من الملف' },
  set: { en: 'First price, set from the file', ar: 'أول سعر، اتحدد من الملف' },
  follows: { en: 'Selling price followed the official price', ar: 'سعر البيع تبع سعر الجمهور' },
  capped: { en: 'Capped to the official price', ar: 'اتقلّل لسعر الجمهور' },
  manual: { en: 'Edited on the medicine form', ar: 'اتعدّل من شاشة الدواء' },
  kept: { en: 'Kept', ar: 'فضل زي ما هو' },
};

/** Price changes made by catalog imports and manual edits for one medicine, newest first. */
export const PriceHistoryList: React.FC<{ medicineId: number }> = ({ medicineId }) => {
  const { lang, pick, money } = useApp();
  const [rows, setRows] = useState<PriceHistoryRow[] | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    const ctl = new AbortController();
    setRows(null);
    setFailed(false);
    fetchPriceHistory(medicineId, ctl.signal)
      .then(setRows)
      .catch((e: any) => {
        if (e?.name !== 'AbortError') setFailed(true);
      });
    return () => ctl.abort();
  }, [medicineId]);

  const price = (v: number | null) => (v === null || v === undefined ? '-' : money(v));

  if (failed) return <div className="text-xs text-rose-600">{pick('Could not load the price history.', 'مقدرناش نحمّل سجل الأسعار.')}</div>;
  if (rows === null) return <div className="text-xs text-slate-400">{pick('Loading...', 'جاري التحميل...')}</div>;
  if (rows.length === 0) return <div className="text-xs text-slate-400">{pick('No price changes recorded yet.', 'لا توجد تغييرات أسعار مسجلة بعد.')}</div>;

  return (
    <div className="space-y-1.5 max-h-60 overflow-y-auto" data-testid="price-history">
      {rows.map((r) => (
        <div key={r.id} className="flex items-center justify-between gap-3 p-2.5 rounded-xl border border-slate-100 text-xs">
          <div>
            <span className="font-semibold text-slate-700">{labelOf(HISTORY_FIELD_LABEL, r.field, lang)}</span>
            {r.rule && <span className="text-slate-400"> • {labelOf(RULE_LABEL, r.rule, lang)}</span>}
            <div className="text-[11px] text-slate-400">
              {formatDate(r.effective_date || r.at, lang)}
              {r.run_id ? ` • ${pick('Import', 'استيراد')} #${r.run_id}` : ''}
            </div>
          </div>
          <span dir="ltr" className="font-mono font-bold text-slate-800 whitespace-nowrap">
            {price(r.old)} → {price(r.new)}
          </span>
        </div>
      ))}
    </div>
  );
};
