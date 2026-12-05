import React, { useCallback, useEffect, useRef, useState } from 'react';
import { BellRing, CalendarClock, MessageCircle, RefreshCw } from 'lucide-react';
import { apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { formatDate, formatNum } from '@/shared/i18n/i18n';
import { AR_DAYS, arCountPhrase } from '@/shared/i18n/arabicCount';
import { unitQty } from '@/shared/i18n/units';

export interface RefillMedicineItem {
  medicine_id: number;
  medicine_name_en: string;
  medicine_name_ar: string;
  quantity: number;
  unit: string;
}

export interface RefillDueItem {
  customer_id: number;
  name_en: string;
  name_ar: string;
  phone: string;
  chronic_conditions: string;
  next_refill_date: string;
  days_overdue: number;
  days_until_due: number;
  is_overdue: boolean;
  last_sale_id: number | null;
  last_sale_date: string | null;
  last_medicines: RefillMedicineItem[];
  whatsapp_url: string;
}

interface RefillsDueResponse {
  items: RefillDueItem[];
  total: number;
  days: number;
}

export interface RefillRadarPanelProps {
  days?: number;
  branchId?: number | null;
  className?: string;
}

export const RefillRadarPanel: React.FC<RefillRadarPanelProps> = ({
  days: initialDays = 7,
  branchId = null,
  className = '',
}) => {
  const { lang, pick, selectedBranchId } = useApp();
  const ar = lang === 'ar';
  const effectiveBranchId = branchId ?? selectedBranchId ?? null;

  const [days, setDays] = useState(initialDays);
  const [items, setItems] = useState<RefillDueItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);

  const seq = useRef(0); // only the newest request may write: a slow answer for an earlier window is dropped
  const load = useCallback(async () => {
    const mine = ++seq.current;
    setLoading(true);
    setFailed(false);
    try {
      const qs = new URLSearchParams({ days: String(days) });
      if (effectiveBranchId != null) qs.set('branch_id', String(effectiveBranchId));
      const res = await apiRequest<RefillsDueResponse>(`/api/shortages/refills-due?${qs.toString()}`);
      if (mine === seq.current) setItems(res.items || []);
    } catch {
      if (mine === seq.current) setFailed(true);
    } finally {
      if (mine === seq.current) setLoading(false);
    }
  }, [days, effectiveBranchId]);

  useEffect(() => {
    load();
  }, [load]);

  const dueBadge = (row: RefillDueItem) => {
    if (row.is_overdue && row.days_overdue > 0) {
      return {
        cls: 'bg-red-100 text-red-700',
        label: ar ? `متأخر ${arCountPhrase(row.days_overdue, AR_DAYS, (n) => formatNum(n, lang))}` : `${row.days_overdue}d overdue`,
      };
    }
    if (row.days_until_due === 0) {
      return {
        cls: 'bg-amber-100 text-amber-800',
        label: ar ? 'موعده اليوم' : 'Due today',
      };
    }
    return {
      cls: 'bg-teal-100 text-teal-800',
      label: ar ? `خلال ${arCountPhrase(row.days_until_due, AR_DAYS, (n) => formatNum(n, lang))}` : `In ${row.days_until_due}d`,
    };
  };

  return (
    <section
      data-testid="refill-radar-panel"
      className={`bg-white rounded-2xl border border-slate-200 p-5 space-y-4 ${className}`}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2.5">
          <div className="w-8 h-8 rounded-xl bg-teal-50 text-teal-700 flex items-center justify-center">
            <BellRing className="w-4 h-4" />
          </div>
          <div>
            <h3 className="font-bold text-sm text-slate-900">
              {ar ? 'رادار إعادة الصرف المزمن' : 'Chronic Patient Refill Radar'}
            </h3>
            <p className="text-[11px] text-slate-500">
              {ar
                ? 'المرضى المستحقون لإعادة صرف العلاج وتذكيرهم عبر واتساب'
                : 'Chronic patients due for medication refills with 1-click WhatsApp reminders'}
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2">
          <select
            aria-label={ar ? 'فترة الاستحقاق' : 'Refill window'}
            value={days}
            onChange={(e) => setDays(Number(e.target.value))}
            className="px-2.5 py-1.5 rounded-xl border border-slate-200 text-xs bg-white font-semibold text-slate-700"
          >
            <option value={0}>{ar ? 'متأخر / اليوم' : 'Overdue / Today'}</option>
            {[7, 14, 30].map((n) => (
              // the window choices use the same counted noun and the same digits as the rows below them
              <option key={n} value={n}>{ar ? `خلال ${arCountPhrase(n, AR_DAYS, (x) => formatNum(x, lang))}` : `Next ${n} days`}</option>
            ))}
          </select>
          <button
            type="button"
            onClick={load}
            aria-label={ar ? 'تحديث' : 'Refresh'}
            className="p-1.5 rounded-xl border border-slate-200 hover:bg-slate-50 text-slate-600 cursor-pointer"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
          </button>
        </div>
      </div>

      {failed && (
        <div role="alert" className="p-3 rounded-xl bg-red-50 text-red-700 text-xs flex items-center justify-between">
          <span>{ar ? 'تعذر تحميل مواعيد إعادة الصرف.' : 'Could not load refill radar.'}</span>
          <button type="button" onClick={load} className="font-bold underline cursor-pointer">
            {ar ? 'إعادة المحاولة' : 'Retry'}
          </button>
        </div>
      )}

      {!failed && loading && (
        <div className="py-6 text-center text-xs text-slate-400">
          {ar ? 'جاري التحميل...' : 'Loading...'}
        </div>
      )}

      {!failed && !loading && items.length === 0 && (
        <div className="py-6 text-center text-xs text-slate-400 border border-dashed border-slate-200 rounded-xl">
          {ar ? 'لا يوجد مرضى مستحقون لإعادة الصرف في هذه الفترة.' : 'No chronic patients due for refill in this window.'}
        </div>
      )}

      {!failed && !loading && items.length > 0 && (
        <div className="space-y-2.5">
          {items.map((row) => {
            const badge = dueBadge(row);
            return (
              <div
                key={row.customer_id}
                className="p-3 rounded-xl border border-slate-200 flex flex-col sm:flex-row sm:items-center justify-between gap-2.5"
              >
                <div className="min-w-0 space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-bold text-sm text-slate-900">
                      {pick(row.name_en, row.name_ar)}
                    </span>
                    <span className={`px-2 py-0.5 rounded-full text-[11px] font-bold ${badge.cls}`}>
                      {badge.label}
                    </span>
                    <span className="inline-flex items-center gap-1 text-[11px] text-slate-500">
                      <CalendarClock className="w-3 h-3" />
                      {formatDate(row.next_refill_date, lang)}
                    </span>
                  </div>
                  <div className="text-xs text-slate-500 flex flex-wrap gap-x-3 gap-y-0.5">
                    {row.phone && <span dir="ltr">{row.phone}</span>}
                    {row.chronic_conditions && (
                      <span className="text-slate-600">{row.chronic_conditions}</span>
                    )}
                  </div>
                  {row.last_medicines.length > 0 && (
                    <div className="flex flex-wrap gap-1 pt-0.5">
                      {row.last_medicines.map((m, idx) => (
                        <span
                          key={`${row.customer_id}-${m.medicine_id}-${idx}`}
                          className="px-2 py-0.5 rounded-lg bg-slate-100 text-slate-700 text-[11px] font-medium"
                        >
                          {pick(m.medicine_name_en, m.medicine_name_ar)} · {unitQty(m.quantity, m.unit, lang, (n) => formatNum(n, lang))}
                        </span>
                      ))}
                    </div>
                  )}
                </div>

                {row.whatsapp_url && (
                  <a
                    href={row.whatsapp_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex items-center justify-center gap-1.5 px-3 py-2 rounded-xl bg-green-700 hover:bg-green-800 text-white text-xs font-bold shrink-0"
                  >
                    <MessageCircle className="w-3.5 h-3.5" />
                    {ar ? 'تذكير واتساب' : 'WhatsApp Reminder'}
                  </a>
                )}
              </div>
            );
          })}
        </div>
      )}
    </section>
  );
};
