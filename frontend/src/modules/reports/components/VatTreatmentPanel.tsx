import React, { useEffect, useState } from 'react';
import { apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { formatNum } from '@/shared/i18n/i18n';
import { LoadError } from '@/shared/ui/LoadError';

/**
 * The owner's VAT treatment screen (#1683).
 *
 * The catalogue taxes everything at the shop rate until someone says otherwise, and a pharmacy's basket is not one
 * rate: an exempt medicine sold beside a taxable supplement used to be charged the shop's VAT. This lists the items
 * that look exempt and are still at the shop rate, so each one is a decision a person makes - one row at a time, no
 * bulk action, because the count of items left is the whole point and the VAT return rests on it.
 *
 * The owner-manual figures at the top come from the same service the VAT report reads, so the two screens cannot
 * disagree; saving a classification reloads the list and moves both at once.
 */

type Treatment = 'shop' | 'exempt' | 'zero';

const TREATMENTS: { id: Treatment; en: string; ar: string }[] = [
  { id: 'shop', en: 'Shop rate', ar: 'ضريبة المحل' },
  { id: 'exempt', en: 'VAT-exempt', ar: 'معفى من الضريبة' },
  { id: 'zero', en: 'Zero-rated', ar: 'صفرية الضريبة' },
];

const REASONS: Record<Treatment, { id: string; en: string; ar: string }[]> = {
  shop: [{ id: 'shop_default', en: 'Back to the shop rate', ar: 'رجوع لضريبة المحل' }],
  exempt: [
    { id: 'vat_exempt_medicine', en: 'VAT-exempt medicine', ar: 'دواء معفى من الضريبة' },
    { id: 'owner_manual', en: 'My own call', ar: 'قرار المالك' },
  ],
  zero: [
    { id: 'zero_rated_export', en: 'Zero-rated', ar: 'صفرية الضريبة' },
    { id: 'owner_manual', en: 'My own call', ar: 'قرار المالك' },
  ],
};

const HINTS: Record<string, { en: string; ar: string }> = {
  medicine_group_code: { en: 'medicine tax code', ar: 'كود ضريبي دوائي' },
  prescription: { en: 'prescription item', ar: 'صنف بروشتة' },
  medicine_category: { en: 'medicine category', ar: 'تصنيف دوائي' },
};

export const VatTreatmentPanel: React.FC<{ branchId?: number | null }> = ({ branchId }) => {
  const { lang, pick, money, notify } = useApp();
  const [data, setData] = useState<any>(null);
  const [err, setErr] = useState('');
  const [tick, setTick] = useState(0);
  const [draft, setDraft] = useState<Record<number, { treatment: Treatment; reason: string }>>({});
  const [saving, setSaving] = useState<number | null>(null);

  useEffect(() => {
    const qs = new URLSearchParams();
    if (branchId) qs.set('branch_id', String(branchId));
    const ctl = new AbortController();
    apiRequest(`/api/catalog/vat-treatment?${qs.toString()}`, { signal: ctl.signal })
      .then((d) => { setData(d); setErr(''); })
      .catch((e: any) => { if (e?.name !== 'AbortError') setErr(e?.message || pick('Could not load the list', 'تعذر تحميل القائمة')); });
    return () => ctl.abort();
  }, [branchId, tick]);

  // The selects start on the treatment the item is stored with, so an unclassified row never looks classified: the
  // owner changes it deliberately rather than saving whatever happened to be pre-selected.
  const choiceOf = (row: any) => draft[row.id] || {
    treatment: (row.tax_treatment || 'shop') as Treatment,
    reason: row.tax_reason_code || REASONS[(row.tax_treatment || 'shop') as Treatment][0].id,
  };

  const save = async (row: any) => {
    const choice = choiceOf(row);
    setSaving(row.id);
    try {
      await apiRequest(`/api/catalog/vat-treatment/${row.id}`, {
        method: 'PATCH',
        body: JSON.stringify({ treatment: choice.treatment, reason_code: choice.reason, note: '' }),
      });
      setDraft((d) => { const next = { ...d }; delete next[row.id]; return next; });
      setTick((t) => t + 1);
      notify(pick(`${row.name_en}: saved`, `${pick(row.name_en, row.name_ar)}: اتحفظ`), 'success');
    } catch (e: any) {
      notify(e?.message || pick('Could not save', 'تعذر الحفظ'), 'error');
    } finally {
      setSaving(null);
    }
  };

  if (err) return <LoadError label={err} onRetry={() => { setErr(''); setTick((t) => t + 1); }} />;
  if (!data) return null;

  const rows: any[] = data.candidates || [];
  const manual = data.owner_manual || { lines: 0, turnover: 0 };

  return (
    <div className="bg-white rounded-2xl border border-slate-200 overflow-hidden" data-testid="vat-treatment-panel">
      <div className="p-5 border-b border-slate-100 flex flex-wrap items-start justify-between gap-3">
        <div>
          <h3 className="font-bold text-slate-900">{pick('VAT treatment of the catalogue', 'الضريبة على الأصناف')}</h3>
          <p className="text-xs text-slate-500">
            {pick('Items that look exempt and are still charged the shop rate. One decision per item.',
              'أصناف شبه معفاة ولسه بتتحسب بضريبة المحل. قرار لكل صنف لوحده.')}
          </p>
        </div>
        <div className="text-xs text-slate-600 text-end space-y-0.5">
          <div>
            <span className="font-bold text-amber-700" data-testid="vat-unclassified">{formatNum(data.unclassified, lang)}</span>{' '}
            {pick('still unclassified', 'لسه محتاجة تصنيف')}
          </div>
          <div>
            <span className="font-bold" data-testid="vat-owner-manual">{formatNum(manual.lines, lang)}</span>{' '}
            {pick('lines classified by hand,', 'سطر بقرار المالك،')}{' '}
            <span className="font-bold">{money(manual.turnover)}</span>
          </div>
        </div>
      </div>

      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="bg-slate-50 text-xs text-slate-500 uppercase">
            <tr>
              <th scope="col" className="px-2 sm:px-4 py-3 text-start">{pick('Item', 'الصنف')}</th>
              <th scope="col" className="hidden md:table-cell px-2 sm:px-4 py-3 text-start">{pick('Why it is listed', 'سبب ظهوره')}</th>
              <th scope="col" className="px-2 sm:px-4 py-3 text-end">{pick('Sold', 'مبيعاته')}</th>
              <th scope="col" className="px-2 sm:px-4 py-3 text-start">{pick('Treatment', 'المعاملة')}</th>
              <th scope="col" className="px-2 sm:px-4 py-3 text-start">{pick('Reason', 'السبب')}</th>
              <th scope="col" className="px-2 sm:px-4 py-3 text-end"></th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {rows.map((row) => {
              const choice = choiceOf(row);
              return (
                <tr key={row.id} className="hover:bg-slate-50/70" data-testid={`vat-row-${row.id}`}>
                  <td className="px-4 py-3">
                    <div className="font-bold text-slate-900 whitespace-normal">{pick(row.name_en, row.name_ar)}</div>
                    <div className="text-[11px] text-slate-500">
                      {row.category || '-'} {row.egs_tax_code ? `• ${row.egs_tax_code}` : ''}
                    </div>
                  </td>
                  <td className="px-4 py-3 text-xs text-slate-600">
                    {(row.hints || []).map((h: string) => (HINTS[h] ? pick(HINTS[h].en, HINTS[h].ar) : h)).join(' • ')}
                  </td>
                  <td className="px-2 sm:px-4 py-3 text-end text-xs font-semibold text-slate-700 whitespace-nowrap">
                    {formatNum(row.sold_lines, lang)} • {money(row.turnover)}
                  </td>
                  <td className="px-4 py-3">
                    <select
                      aria-label={pick('VAT treatment', 'المعاملة الضريبية')}
                      value={choice.treatment}
                      onChange={(e) => {
                        const treatment = e.target.value as Treatment;
                        setDraft((d) => ({ ...d, [row.id]: { treatment, reason: REASONS[treatment][0].id } }));
                      }}
                      className="px-2 py-1.5 rounded-lg border border-slate-200 text-xs"
                    >
                      {TREATMENTS.map((t) => <option key={t.id} value={t.id}>{pick(t.en, t.ar)}</option>)}
                    </select>
                  </td>
                  <td className="px-4 py-3">
                    <select
                      aria-label={pick('Reason', 'السبب')}
                      value={choice.reason}
                      onChange={(e) => setDraft((d) => ({ ...d, [row.id]: { treatment: choice.treatment, reason: e.target.value } }))}
                      className="px-2 py-1.5 rounded-lg border border-slate-200 text-xs"
                    >
                      {REASONS[choice.treatment].map((r) => <option key={r.id} value={r.id}>{pick(r.en, r.ar)}</option>)}
                    </select>
                  </td>
                  <td className="px-2 sm:px-4 py-3 text-end">
                    <button
                      type="button"
                      onClick={() => save(row)}
                      disabled={saving === row.id}
                      className="px-3 py-1.5 rounded-lg bg-teal-700 text-white text-xs font-bold disabled:opacity-50"
                    >
                      {saving === row.id ? pick('Saving…', 'بيتحفظ…') : pick('Save', 'حفظ')}
                    </button>
                  </td>
                </tr>
              );
            })}
            {rows.length === 0 && (
              <tr>
                <td colSpan={6} className="px-2 sm:px-4 py-6 text-center text-xs text-slate-500">
                  {pick('Nothing left to classify.', 'لا توجد أصناف محتاجة تصنيف.')}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
};
