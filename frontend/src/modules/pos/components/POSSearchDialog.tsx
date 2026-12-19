import React from 'react';
import { ArrowLeftRight, ClipboardList, ScanBarcode } from 'lucide-react';
import { useApp } from '@/shared/state/AppContext';
import { formatNum } from '@/shared/i18n/i18n';
import { MedicineItem } from '@/shared/types';
import { MedImage } from '@/shared/ui/MedImage';

interface Props {
  search: string;
  onSearchChange: (v: string) => void;
  filteredMeds: MedicineItem[];
  hi: number;
  inputRef: React.RefObject<HTMLInputElement | null>;
  onKeyDown: (e: React.KeyboardEvent<HTMLInputElement>) => void;
  onPick: (m: MedicineItem) => void;
  onAlternatives: (medicineId: number) => void;
  onLogShortage: (itemName: string, medicineId: number | null) => void;
  onClose: () => void;
  nearExpiryDays?: number;
}

import { expiryHint, expiryText, DEFAULT_NEAR_EXPIRY_DAYS } from '@/modules/pos/lib/expiryHint';


/** Medicine search dialog (F2 or "/"): scan or type, arrows to move, Enter to add, Esc to close. Rendered only while open. */
export const POSSearchDialog: React.FC<Props> = ({
  search, onSearchChange, filteredMeds, hi, inputRef, onKeyDown, onPick, onAlternatives, onLogShortage, onClose, nearExpiryDays = DEFAULT_NEAR_EXPIRY_DAYS,
}) => {
  const { lang, t, pick, money } = useApp();
  const L = (ar: string, en: string) => (lang === 'ar' ? ar : en);
  return (
    <div data-testid="pos-search-dialog" className="fixed inset-0 z-50 bg-slate-900/50 flex items-start justify-center p-4 pt-16" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="w-full max-w-3xl bg-white rounded-2xl shadow-2xl border border-slate-200 overflow-hidden">
        <div className="p-3 border-b border-slate-100 relative">
          <ScanBarcode className="w-5 h-5 text-teal-700 absolute start-6 top-6" />
          <input
            data-testid="pos-search-input"
            ref={inputRef}
            autoFocus
            type="text"
            value={search}
            onChange={(e) => onSearchChange(e.target.value)}
            onKeyDown={onKeyDown}
            placeholder={t('scanOrSearch')}
            className="w-full ps-11 pe-4 py-3 rounded-xl bg-slate-50 border border-slate-200 text-sm focus:border-teal-600 focus:bg-white outline-none"
          />
        </div>
        <div className="max-h-[55vh] overflow-y-auto divide-y divide-slate-100">
          {search.trim() === '' && <div className="text-center text-xs text-slate-400 py-8">{L('اكتب اسم الدواء أو الباركود. ↑ ↓ للتنقل، Enter للإضافة، Esc للإغلاق', 'Type a name or barcode. Arrows to move, Enter to add, Esc to close')}</div>}
          {search.trim() !== '' && filteredMeds.length === 0 && (
            <div className="text-center py-8 space-y-2.5">
              <div className="text-xs text-slate-400">{L('لا توجد نتائج', 'No results')}</div>
              <button
                type="button"
                onClick={() => onLogShortage(search.trim(), null)}
                className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-xl bg-teal-700 hover:bg-teal-800 text-white text-xs font-bold cursor-pointer"
              >
                <ClipboardList className="w-3.5 h-3.5" />
                {L('تسجيل في سجل النواقص', 'Log to Shortage Radar')}
              </button>
            </div>
          )}
          {search.trim() !== '' && filteredMeds.slice(0, 30).map((med, i) => {
            const out = med.available_quantity <= 0 && (med.available_tablets || 0) <= 0;
            const active = i === hi;
            return (
              <div
                key={med.id}
                ref={active ? (el) => el?.scrollIntoView?.({ block: 'nearest' }) : undefined}
                className={`flex items-center gap-2 px-3 py-2 ${active ? 'bg-teal-50' : 'bg-white hover:bg-slate-50'}`}
              >
                <button
                  type="button"
                  disabled={out}
                  onClick={() => onPick(med)}
                  className={`flex-1 min-w-0 flex items-center gap-3 text-start ${out ? 'opacity-55 cursor-not-allowed' : 'cursor-pointer'}`}
                >
                  <MedImage src={med.image_url} name={med.name_en} size={44} />
                  <div className="flex-1 min-w-0">
                    <div className="font-bold text-sm text-slate-900 truncate">{pick(med.name_en, med.name_ar)} <span className="font-normal text-slate-500 text-xs">{med.strength}</span></div>
                    <div className="text-[11px] text-slate-400 truncate">{med.active_ingredient} • {med.nearest_batch_number || '-'} • {expiryText(med.nearest_expiry, lang)}{expiryHint(med.nearest_expiry, nearExpiryDays) !== 'ok' && <span className="ms-1 px-1.5 rounded-md bg-amber-100 text-amber-800 font-bold">{L('قريب الانتهاء', 'Near expiry')}</span>}</div>
                  </div>
                  <div className="text-end shrink-0">
                    <div className="font-extrabold text-teal-700 text-sm">{money(med.selling_price)}</div>
                    <div className={`text-[11px] font-bold ${out ? 'text-rose-600' : med.is_low_stock ? 'text-amber-700' : 'text-emerald-700'}`}>{out ? L('نفد', 'Out') : `${formatNum(med.available_quantity, lang)} ${L('علبة', 'box')}`}</div>
                  </div>
                </button>
                <button
                  type="button"
                  onClick={() => onAlternatives(med.id)}
                  title={L('البدائل بالمادة الفعالة', 'Smart alternatives')}
                  className="shrink-0 inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-teal-200 bg-teal-50 hover:bg-teal-100 text-teal-800 text-[11px] font-bold cursor-pointer"
                >
                  <ArrowLeftRight className="w-3.5 h-3.5" />
                  {L('بدائل', 'Alt')}
                </button>
                {out && (
                  <button
                    type="button"
                    onClick={() => onLogShortage(pick(med.name_en, med.name_ar), med.id)}
                    title={L('تسجيل ناقص', 'Log shortage')}
                    className="shrink-0 inline-flex items-center gap-1 px-2 py-1.5 rounded-lg border border-amber-200 bg-amber-50 hover:bg-amber-100 text-amber-800 text-[11px] font-bold cursor-pointer"
                  >
                    <ClipboardList className="w-3.5 h-3.5" />
                  </button>
                )}
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
};
