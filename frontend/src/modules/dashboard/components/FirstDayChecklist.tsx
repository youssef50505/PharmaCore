import React, { useEffect, useState } from 'react';
import { CheckCircle2, Circle } from 'lucide-react';
import { apiRequest } from '@/shared/api/api';
import { formatNum } from '@/shared/i18n/i18n';
import { useApp } from '@/shared/state/AppContext';

interface Step {
  key: string; label_ar: string; label_en: string; status: 'PASS' | 'FAIL';
  detail_ar: string; detail_en: string; fix_ar: string; fix_en: string; page: string | null;
}
interface Data { steps: Step[]; done: number; total: number; all_done: boolean }

/** Owner-only checklist for the first day, read from GET /api/admin/first-day (same checks as scripts/go_live_check.py). */
export const FirstDayChecklist: React.FC<{ refreshKey?: number }> = ({ refreshKey = 0 }) => {
  const { lang, setPage } = useApp();
  const ar = lang === 'ar';
  const [data, setData] = useState<Data | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    apiRequest<Data>('/api/admin/first-day').then((d) => { setData(d); setFailed(false); }).catch(() => setFailed(true));
  }, [refreshKey]);

  if (failed && !data) return null;
  if (!data) return null;
  if (data.all_done) {
    return (
      <div data-testid="first-day" data-all-done="1" className="rounded-2xl border border-emerald-200 bg-emerald-50 text-emerald-800 text-sm font-bold px-4 py-3 flex items-center gap-2">
        <CheckCircle2 className="w-4 h-4" /> {ar ? 'تجهيز أول يوم خلص: كل الخطوات تمام' : 'First-day setup is complete: every step is done'}
      </div>
    );
  }
  return (
    <section data-testid="first-day" className="bg-white rounded-2xl border border-amber-200 p-5">
      <div className="flex items-center justify-between mb-3">
        <h4 className="font-bold text-sm text-slate-900">{ar ? 'تجهيز أول يوم شغل' : 'First-day setup'}</h4>
        <span className="text-xs font-bold text-amber-700">{ar ? `${formatNum(data.done, 'ar')} من ${formatNum(data.total, 'ar')} خلصوا` : `${data.done} of ${data.total} done`}</span>
      </div>
      <ol className="space-y-2.5">
        {data.steps.map((s) => (
          <li key={s.key} data-testid={`first-day-${s.key}`} data-done={s.status === 'PASS' ? '1' : '0'} className="flex items-start gap-3 text-sm">
            {s.status === 'PASS'
              ? <CheckCircle2 className="w-5 h-5 text-emerald-600 shrink-0" aria-label={ar ? 'تم' : 'Done'} />
              : <Circle className="w-5 h-5 text-slate-300 shrink-0" aria-label={ar ? 'لسه' : 'Not yet'} />}
            <div className="flex-1">
              <div className={s.status === 'PASS' ? 'text-slate-500' : 'font-semibold text-slate-900'}>{ar ? s.label_ar : s.label_en}</div>
              <div className="text-[11px] text-slate-500">{s.status === 'PASS' ? (ar ? s.detail_ar : s.detail_en) : (ar ? s.fix_ar : s.fix_en)}</div>
            </div>
            {s.status === 'FAIL' && s.page && s.page !== 'security' && (
              <button type="button" onClick={() => setPage(s.page as any)} className="text-xs font-semibold text-teal-700 hover:underline">{ar ? 'روح' : 'Go'}</button>
            )}
          </li>
        ))}
      </ol>
    </section>
  );
};
