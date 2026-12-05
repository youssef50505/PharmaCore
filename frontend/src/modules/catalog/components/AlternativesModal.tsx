import React, { useEffect, useState } from 'react';
import { ArrowLeftRight, Building2, Loader2, PackageCheck, Pill, X } from 'lucide-react';
import { apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { formatDate, formatNum } from '@/shared/i18n/i18n';

export interface AlternativeBranchStock {
  branch_id: number;
  branch_name_en: string;
  branch_name_ar: string;
  available_boxes: number;
  available_loose_units?: number;  // the loose tablets of opened boxes: 0 boxes with 5 tablets is stock, not nothing
}

export interface AlternativeMedicine {
  id: number;
  name_en: string;
  name_ar: string;
  brand_name: string;
  active_ingredient: string;
  strength: string;
  dosage_form: string;
  package_size?: string;
  barcode: string;
  category?: string;
  selling_price: number;
  requires_prescription?: boolean;
  available_boxes: number;
  available_loose_units?: number;
  nearest_expiry: string | null;
  other_branches: AlternativeBranchStock[];
}

export interface AlternativesResponse {
  source: AlternativeMedicine;
  exact_generics: AlternativeMedicine[];
  therapeutic_peers: AlternativeMedicine[];
}

export interface AlternativesModalProps {
  medicineId: number | null;
  branchId?: number | null;
  onClose: () => void;
  onSelect: (alt: AlternativeMedicine) => void;
}

export const AlternativesModal: React.FC<AlternativesModalProps> = ({
  medicineId,
  branchId,
  onClose,
  onSelect,
}) => {
  const { lang, pick, money } = useApp();
  const L = (ar: string, en: string) => (lang === 'ar' ? ar : en);

  const [data, setData] = useState<AlternativesResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (medicineId === null) {
      setData(null);
      setError(null);
      return;
    }
    const ctl = new AbortController();
    setLoading(true);
    setError(null);
    const qs = branchId ? `?branch_id=${branchId}` : '';
    apiRequest<AlternativesResponse>(`/api/clinical/alternatives/${medicineId}${qs}`, {
      signal: ctl.signal,
    })
      .then((res) => {
        if (!ctl.signal.aborted) setData(res);
      })
      .catch((err: any) => {
        if (!ctl.signal.aborted) setError(err?.message || L('تعذر تحميل البدائل', 'Failed to load alternatives'));
      })
      .finally(() => {
        if (!ctl.signal.aborted) setLoading(false);
      });
    return () => ctl.abort();
  }, [medicineId, branchId]);

  useEffect(() => {
    if (medicineId === null) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [medicineId, onClose]);

  if (medicineId === null) return null;

  const renderCard = (alt: AlternativeMedicine, isExact: boolean) => {
    const loose = alt.available_loose_units ?? 0;
    const inStock = alt.available_boxes > 0 || loose > 0;
    const sourcePrice = data?.source?.selling_price ?? 0;
    const priceDiff = sourcePrice > 0 ? alt.selling_price - sourcePrice : 0;

    return (
      <div
        key={alt.id}
        className={`rounded-2xl border p-3.5 transition-colors ${
          inStock
            ? 'border-slate-200 bg-white hover:border-teal-300'
            : 'border-slate-200 bg-slate-50/80 opacity-85'
        }`}
      >
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0 flex-1 space-y-1">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="font-bold text-sm text-slate-900 truncate">
                {pick(alt.name_en, alt.name_ar)}
              </span>
              {isExact && (
                <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-teal-50 text-teal-700 border border-teal-200">
                  {L('مطابق تماماً', 'Exact Generic')}
                </span>
              )}
              {alt.requires_prescription && (
                <span className="px-1.5 py-0.5 rounded-full text-[10px] font-bold bg-sky-50 text-sky-700 border border-sky-200">
                  Rx
                </span>
              )}
            </div>
            <div className="text-xs text-slate-500 flex flex-wrap items-center gap-x-2 gap-y-0.5">
              {alt.active_ingredient && <span className="font-medium text-slate-700">{alt.active_ingredient}</span>}
              {alt.strength && <span>• {alt.strength}</span>}
              {alt.dosage_form && <span>• {alt.dosage_form}</span>}
              {alt.brand_name && <span>• {alt.brand_name}</span>}
            </div>

            <div className="flex flex-wrap items-center gap-1.5 pt-1">
              <span
                className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-lg text-[11px] font-bold ${
                  inStock ? 'bg-emerald-50 text-emerald-700' : 'bg-rose-50 text-rose-700'
                }`}
              >
                <PackageCheck className="w-3 h-3" />
                {alt.available_boxes > 0
                  ? `${L('متاح', 'In stock')}: ${formatNum(alt.available_boxes, lang)} ${L('علبة', 'boxes')}`
                    + (loose > 0 ? ` + ${formatNum(loose, lang)} ${L('قرص', 'tablets')}` : '')
                  : loose > 0
                    ? `${L('علبة مفتوحة', 'Opened box')}: ${formatNum(loose, lang)} ${L('قرص', 'tablets')}`
                    : L('غير متوفر بالفرع', 'Out of stock here')}
              </span>
              {alt.nearest_expiry && (
                <span className="text-[11px] text-slate-500 px-2 py-0.5 rounded-lg bg-slate-100">
                  {L('أقرب صلاحية', 'Nearest exp')}: {formatDate(alt.nearest_expiry, lang)}
                </span>
              )}
              {alt.other_branches.map((br) => (
                <span
                  key={br.branch_id}
                  className="inline-flex items-center gap-1 text-[11px] font-semibold px-2 py-0.5 rounded-lg bg-indigo-50 text-indigo-700"
                >
                  <Building2 className="w-3 h-3" />
                  {pick(br.branch_name_en, br.branch_name_ar)}: {formatNum(br.available_boxes, lang)}
                  {(br.available_loose_units ?? 0) > 0 ? ` + ${formatNum(br.available_loose_units ?? 0, lang)} ${L('قرص', 'tablets')}` : ''}
                </span>
              ))}
            </div>
          </div>

          <div className="flex flex-col items-end gap-2 shrink-0">
            <div className="text-end">
              <div className="font-extrabold text-sm text-slate-900">{money(alt.selling_price)}</div>
              {Math.abs(priceDiff) >= 0.01 && (
                <div
                  className={`text-[10px] font-bold ${
                    priceDiff < 0 ? 'text-emerald-700' : 'text-amber-700'
                  }`}
                >
                  {priceDiff < 0
                    ? `${L('أوفر', 'Cheaper')} ${money(Math.abs(priceDiff))}`
                    : `+${money(priceDiff)}`}
                </div>
              )}
            </div>
            <button
              type="button"
              disabled={!inStock}
              onClick={() => onSelect(alt)}
              className={`px-3 py-1.5 rounded-xl text-xs font-bold flex items-center gap-1 transition-colors ${
                inStock
                  ? 'bg-teal-700 hover:bg-teal-800 text-white cursor-pointer'
                  : 'bg-slate-200 text-slate-400 cursor-not-allowed'
              }`}
            >
              <ArrowLeftRight className="w-3.5 h-3.5" />
              {L('استبدال / اختيار', 'Replace / Select')}
            </button>
          </div>
        </div>
      </div>
    );
  };

  return (
    <div
      className="fixed inset-0 bg-slate-900/60 z-50 flex items-center justify-center p-4"
      onClick={onClose}
      role="dialog"
      aria-modal="true"
    >
      <div
        className="bg-white rounded-3xl w-full max-w-2xl max-h-[85vh] flex flex-col shadow-2xl overflow-hidden"
        dir={lang === 'ar' ? 'rtl' : 'ltr'}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between px-6 py-4 border-b border-slate-100">
          <div className="flex items-center gap-2.5 min-w-0">
            <div className="w-9 h-9 rounded-2xl bg-teal-50 text-teal-700 flex items-center justify-center shrink-0">
              <Pill className="w-5 h-5" />
            </div>
            <div className="min-w-0">
              <h3 className="font-extrabold text-slate-900 text-base truncate">
                {L('البدائل والمثائل الذكية', 'Smart Generics & Alternatives')}
              </h3>
              {data?.source && (
                <p className="text-xs text-slate-500 truncate">
                  {pick(data.source.name_en, data.source.name_ar)} •{' '}
                  {data.source.active_ingredient || L('بدون مادة فعالة مسجلة', 'No active ingredient')}{' '}
                  {data.source.strength ? `(${data.source.strength})` : ''} • {money(data.source.selling_price)}
                </p>
              )}
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label={L('إغلاق', 'Close')}
            className="p-1.5 rounded-xl text-slate-500 hover:bg-slate-100 cursor-pointer"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        <div className="p-6 overflow-y-auto space-y-5 flex-1">
          {loading && (
            <div className="py-12 flex flex-col items-center justify-center gap-2 text-slate-500 text-sm">
              <Loader2 className="w-6 h-6 animate-spin text-teal-700" />
              <span>{L('جاري البحث عن البدائل...', 'Finding alternatives...')}</span>
            </div>
          )}

          {error && !loading && (
            <div className="rounded-2xl border border-rose-200 bg-rose-50 text-rose-800 p-4 text-sm">
              {error}
            </div>
          )}

          {!loading && !error && data && (
            <>
              <section className="space-y-2.5">
                <div className="flex items-center justify-between">
                  <h4 className="font-bold text-xs uppercase tracking-wide text-teal-800">
                    {L('المثائل المطابقة (نفس المادة الفعالة والتركيز)', 'Exact Generics (Same Ingredient & Strength)')}
                  </h4>
                  <span className="px-2 py-0.5 rounded-full text-[11px] font-bold bg-teal-100 text-teal-800">
                    {formatNum(data.exact_generics.length, lang)}
                  </span>
                </div>
                {data.exact_generics.length === 0 ? (
                  <div className="rounded-2xl border border-dashed border-slate-200 p-4 text-xs text-slate-400 text-center">
                    {L('لا توجد مثائل مطابقة مسجلة في الكتالوج.', 'No exact generics found in catalog.')}
                  </div>
                ) : (
                  <div className="space-y-2">
                    {data.exact_generics.map((alt) => renderCard(alt, true))}
                  </div>
                )}
              </section>

              <section className="space-y-2.5">
                <div className="flex items-center justify-between">
                  <h4 className="font-bold text-xs uppercase tracking-wide text-slate-600">
                    {L('بدائل علاجية قريبة', 'Therapeutic Peers')}
                  </h4>
                  <span className="px-2 py-0.5 rounded-full text-[11px] font-bold bg-slate-100 text-slate-700">
                    {formatNum(data.therapeutic_peers.length, lang)}
                  </span>
                </div>
                {data.therapeutic_peers.length === 0 ? (
                  <div className="rounded-2xl border border-dashed border-slate-200 p-4 text-xs text-slate-400 text-center">
                    {L('لا توجد بدائل قريبة أخرى.', 'No therapeutic peers found.')}
                  </div>
                ) : (
                  <div className="space-y-2">
                    {data.therapeutic_peers.map((alt) => renderCard(alt, false))}
                  </div>
                )}
              </section>
            </>
          )}
        </div>
      </div>
    </div>
  );
};
