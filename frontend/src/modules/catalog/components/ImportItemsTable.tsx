import React, { useMemo, useState } from 'react';
import { useApp } from '@/shared/state/AppContext';
import { formatNum, formatPct } from '@/shared/i18n/i18n';
import {
  ACTION_HINT,
  ACTION_LABEL,
  ACTION_ORDER,
  ACTION_TONE,
  conflictText,
  FIELD_LABEL,
  ImportItem,
  ImportPriceChange,
  ISSUE_LABEL,
  labelOf,
  MATCHED_BY_LABEL,
  PlanAction,
} from '@/modules/catalog/lib/catalogImport';

/** Rows of an import plan, problems first. Each row says what will happen, what is wrong and why. */
export const ImportItemsTable: React.FC<{
  items: ImportItem[];
  counts: Partial<Record<PlanAction, number>>;
  total: number;
  truncated: boolean;
  /** which actions show first (the default hides the "no change" rows, which only add noise) */
  initialFilter?: PlanAction | 'all' | 'attention';
}> = ({ items, counts, total, truncated, initialFilter = 'attention' }) => {
  const { lang, pick, money } = useApp();
  const [filter, setFilter] = useState<PlanAction | 'all' | 'attention'>(initialFilter);

  const attention: PlanAction[] = ['error', 'conflict', 'unmatched', 'held'];
  const shown = useMemo(
    () =>
      items.filter((i) => {
        if (filter === 'all') return true;
        if (filter === 'attention') return attention.includes(i.action) || i.issues.some((x) => x.level === 'warning');
        return i.action === filter;
      }),
    [items, filter],
  );
  const attentionCount = attention.reduce((n, a) => n + (counts[a] ?? 0), 0);
  const num = (n: number) => formatNum(n, lang);
  const val = (v: unknown) => (v === null || v === undefined || v === '' ? '-' : String(v));
  const priceText = (v: string | null) => (v === null || v === undefined ? '-' : money(Number(v)));

  const chips: { id: PlanAction | 'all' | 'attention'; text: string; n: number }[] = [
    { id: 'attention', text: pick('Needs attention', 'محتاج انتباه'), n: attentionCount },
    ...ACTION_ORDER.filter((a) => (counts[a] ?? 0) > 0).map((a) => ({ id: a, text: labelOf(ACTION_LABEL, a, lang), n: counts[a] ?? 0 })),
    { id: 'all', text: pick('All rows', 'كل الصفوف'), n: total },
  ];

  const priceLine = (p: ImportPriceChange) => (
    <div className="text-[11px] text-slate-600 space-y-0.5">
      {p.new_official !== null && (
        <div>
          {pick('Official price', 'سعر الجمهور')}: <span dir="ltr" className="font-mono">{priceText(p.old_official)} → {priceText(p.new_official)}</span>
          {p.change_pct !== null && <span className="ms-1 font-bold">({formatPct(Number(p.change_pct), lang, true)})</span>}
        </div>
      )}
      {p.new_selling !== null && p.old_selling !== p.new_selling && (
        <div>
          {pick('Selling price', 'سعر البيع')}: <span dir="ltr" className="font-mono">{priceText(p.old_selling)} → {priceText(p.new_selling)}</span>
        </div>
      )}
    </div>
  );

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap gap-2" role="group" aria-label={pick('Filter rows', 'تصفية الصفوف')}>
        {chips.map((c) => (
          <button
            key={c.id}
            type="button"
            aria-pressed={filter === c.id}
            onClick={() => setFilter(c.id)}
            className={`px-3 py-1.5 rounded-full text-xs font-bold border cursor-pointer ${
              filter === c.id ? 'bg-teal-700 text-white border-teal-700' : 'bg-white text-slate-700 border-slate-200 hover:bg-slate-50'
            }`}
          >
            {c.text} <span className="opacity-80">{num(c.n)}</span>
          </button>
        ))}
      </div>

      {truncated && (
        <p className="text-xs text-amber-800 bg-amber-50 border border-amber-200 rounded-xl px-3 py-2">
          {pick(
            `The list shows the first ${num(items.length)} of ${num(total)} rows, problems first. All rows are still processed.`,
            `القائمة بتعرض أول ${num(items.length)} من ${num(total)} صف، والمشاكل الأول. كل الصفوف بتتعالج برضه.`,
          )}
        </p>
      )}

      <div className="overflow-x-auto rounded-xl border border-slate-200">
        <table className="w-full text-sm">
          <thead className="bg-slate-50 text-xs text-slate-500 border-b border-slate-200">
            <tr>
              <th className="px-3 py-2 text-start">{pick('Line', 'السطر')}</th>
              <th className="px-3 py-2 text-start">{pick('Result', 'النتيجة')}</th>
              <th className="px-3 py-2 text-start">{pick('Product', 'الصنف')}</th>
              <th className="px-3 py-2 text-start">{pick('Details', 'التفاصيل')}</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {shown.map((it, idx) => (
              <tr key={`${it.lines.join('-')}-${idx}`} className="align-top">
                <td className="px-3 py-2 font-mono text-xs text-slate-500" dir="ltr">{it.lines.map((l) => formatNum(l, lang)).join(', ')}</td>
                <td className="px-3 py-2">
                  <span className={`inline-block px-2 py-0.5 rounded-full text-[11px] font-bold ${ACTION_TONE[it.action]}`} title={labelOf(ACTION_HINT, it.action, lang)}>
                    {labelOf(ACTION_LABEL, it.action, lang)}
                  </span>
                </td>
                <td className="px-3 py-2">
                  <div className="font-semibold text-slate-900">{it.label || '-'}</div>
                  {it.matched_by && (
                    <div className="text-[11px] text-slate-400">
                      {pick('Matched by', 'اتطابق بـ')} {labelOf(MATCHED_BY_LABEL, it.matched_by, lang)}
                    </div>
                  )}
                </td>
                <td className="px-3 py-2 space-y-1">
                  {it.reason && <div className="text-xs text-slate-700">{conflictText(it, lang)}</div>}
                  {it.held_price && <div className="text-xs text-amber-800 font-semibold">{it.held_price}</div>}
                  {it.price && priceLine(it.price)}
                  {it.opening_stock && (
                    <div className="text-[11px] text-emerald-800 font-semibold" data-testid="opening-stock-line">
                      {pick(`Opening stock: ${num(it.opening_stock.units)} units in ${num(it.opening_stock.lots)} batch(es)`, `رصيد افتتاحي: ${num(it.opening_stock.units)} وحدة في ${num(it.opening_stock.lots)} تشغيلة`)}
                    </div>
                  )}
                  {it.changes && Object.keys(it.changes).length > 0 && (
                    <ul className="text-[11px] text-slate-600 space-y-0.5">
                      {Object.entries(it.changes).map(([field, [from, to]]) => (
                        <li key={field}>
                          {labelOf(FIELD_LABEL, field, lang)}: <span dir="auto">{val(from)}</span> {lang === 'ar' ? '←' : '→'} <span dir="auto" className="font-semibold">{val(to)}</span>
                        </li>
                      ))}
                    </ul>
                  )}
                  {it.issues.map((iss, k) => (
                    <div key={k} className={`text-[11px] ${iss.level === 'error' ? 'text-rose-700' : 'text-amber-700'}`}>
                      <span className="font-bold">{labelOf(ISSUE_LABEL, iss.code, lang)}</span>
                      {lang === 'ar' && iss.field && <span className="text-slate-500"> — {labelOf(FIELD_LABEL, iss.field, lang)}</span>}
                      {iss.message && lang !== 'ar' && <span dir="auto" className="text-slate-500"> ({iss.message})</span>}
                      {iss.value && <span dir="auto" className="text-slate-500">: {iss.value}</span>}
                    </div>
                  ))}
                </td>
              </tr>
            ))}
            {shown.length === 0 && (
              <tr>
                <td colSpan={4} className="px-3 py-8 text-center text-xs text-slate-400">
                  {filter === 'attention' ? pick('Nothing needs attention.', 'لا يوجد شيء محتاج انتباه.') : pick('No rows in this view.', 'لا توجد صفوف هنا.')}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
};
