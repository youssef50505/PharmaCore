import React, { useEffect, useState } from 'react';
import { apiRequest } from '@/shared/api/api';
import { formatNum } from '@/shared/i18n/i18n';
import { useApp } from '@/shared/state/AppContext';

const KEY = 'pharmacore_first_steps_dismissed';

interface Step { id: string; ar: string; en: string; page: string; done: boolean }

/** Owner-only "start here" card for a brand-new pharmacy. Read-only: it only reads existing APIs
 *  and disappears once every step is done or the owner dismisses it. */
export const FirstStepsChecklist: React.FC<{ totalMedicines?: number }> = ({ totalMedicines }) => {
  const { lang, setPage, selectedBranchId } = useApp();
  const ar = lang === 'ar';
  const [dismissed, setDismissed] = useState(() => localStorage.getItem(KEY) === '1');
  const [steps, setSteps] = useState<Step[] | null>(null);
  useEffect(() => {
    if (dismissed) return;
    const qs = selectedBranchId ? `?branch_id=${selectedBranchId}` : '';
    Promise.all([
      totalMedicines === undefined ? apiRequest<any>(`/api/dashboard/summary${qs}`).catch(() => null) : { kpis: { total_medicines: totalMedicines } },
      apiRequest<any[]>('/api/users').catch(() => null),
      apiRequest<any[]>(`/api/shifts?limit=10${selectedBranchId ? `&branch_id=${selectedBranchId}` : ''}`).catch(() => null),
      apiRequest<any>(`/api/kpi/owner${qs}`).catch(() => null),
    ]).then(([sum, users, shifts, kpi]) => {
      if (!sum && !users && !shifts && !kpi) return;
      const list = Array.isArray(users) ? users : [];
      const sh = Array.isArray(shifts) ? shifts : [];
      const sold = (kpi?.trend || []).some((p: any) => p.revenue > 0);
      setSteps([
        { id: 'staff', ar: 'ضيف أول موظف', en: 'Add your first employee', page: 'employees', done: list.length > 1 },
        { id: 'meds', ar: 'ضيف الأدوية (واحد واحد أو استيراد CSV)', en: 'Add medicines (one by one or CSV import)', page: 'medicines', done: (sum?.kpis?.total_medicines ?? 0) > 0 },
        { id: 'shift', ar: 'افتح أول شيفت', en: 'Open your first shift', page: 'shifts', done: sh.length > 0 },
        { id: 'sale', ar: 'اعمل أول بيعة من الكاشير', en: 'Make your first sale at the POS', page: 'pos', done: sold },
        { id: 'close', ar: 'اقفل الشيفت واعمل تقفيل اليوم', en: 'Close the shift (daily closing)', page: 'shifts', done: sh.some((s) => s.status === 'closed') },
      ]);
    });
  }, [dismissed, selectedBranchId]);

  if (dismissed || !steps || steps.every((s) => s.done)) return null;
  const left = steps.filter((s) => !s.done).length;
  const dismiss = () => { localStorage.setItem(KEY, '1'); setDismissed(true); };
  return (
    <section data-testid="first-steps" className="bg-white rounded-2xl border border-teal-200 p-4 print:hidden">
      <div className="flex items-center justify-between mb-3">
        <h2 className="font-bold text-teal-800 text-sm">
          {ar ? 'ابدأ من هنا' : 'Start here'} <span className="text-xs font-normal text-slate-500">• {ar ? `فاضل ${formatNum(left, lang)} من ${formatNum(steps.length, lang)}` : `${left} of ${steps.length} left`}</span>
        </h2>
        <button type="button" data-testid="first-steps-dismiss" onClick={dismiss} className="text-xs text-slate-500 hover:text-slate-800">{ar ? 'إخفاء' : 'Hide'}</button>
      </div>
      <ol className="space-y-2">
        {steps.map((s, i) => (
          <li key={s.id} data-done={s.done ? '1' : '0'} className="flex items-center gap-3 text-sm">
            <span className={`w-6 h-6 shrink-0 rounded-full flex items-center justify-center text-xs font-bold ${s.done ? 'bg-teal-600 text-white' : 'bg-slate-100 text-slate-600'}`}>{s.done ? '✓' : i + 1}</span>
            <span className={s.done ? 'text-slate-400 line-through' : 'text-slate-800'}>{ar ? s.ar : s.en}</span>
            {!s.done && <button type="button" onClick={() => setPage(s.page as any)} className="ms-auto text-xs font-semibold text-teal-700 hover:underline">{ar ? 'روح' : 'Go'}</button>}
          </li>
        ))}
      </ol>
    </section>
  );
};
