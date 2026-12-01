import React, { useEffect, useState } from 'react';
import { CalendarDays } from 'lucide-react';
import { apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { formatHM } from '@/shared/i18n/dateFormat';

export interface RotaWarning { code: string; message_ar: string; message_en: string }
export interface RotaSlot {
  id: number; user_id: number; name_ar: string; name_en: string; weekday: number; start_time: string; end_time: string;
  overnight: boolean; hours: number; note: string; warnings: RotaWarning[];
}

// Egyptian week: Saturday first. weekday numbers follow Python (0 = Monday).
export const WEEK_ORDER = [5, 6, 0, 1, 2, 3, 4];
export const DAY_AR = ['الاثنين', 'الثلاثاء', 'الأربعاء', 'الخميس', 'الجمعة', 'السبت', 'الأحد'];
export const DAY_EN = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];
export const todayWeekday = () => (new Date().getDay() + 6) % 7;

/** The signed-in employee's own weekly schedule (read only). */
export const MyRota: React.FC = () => {
  const { lang } = useApp();
  const ar = lang === 'ar';
  const [slots, setSlots] = useState<RotaSlot[] | null>(null);
  useEffect(() => {
    apiRequest<{ entries?: RotaSlot[] }>('/api/rota/mine').then((r) => setSlots(Array.isArray(r?.entries) ? (r.entries as RotaSlot[]) : [])).catch(() => setSlots([]));
  }, []);
  if (!slots || slots.length === 0) return null;
  const today = todayWeekday();
  return (
    <div className="bg-white border border-slate-200 rounded-2xl p-4" data-testid="my-rota">
      <div className="font-bold text-sm flex items-center gap-2 mb-3"><CalendarDays className="w-4 h-4 text-teal-700" />{ar ? 'جدول مواعيدي الأسبوعي' : 'My weekly schedule'}</div>
      <div className="grid gap-2 sm:grid-cols-4 lg:grid-cols-7">
        {WEEK_ORDER.map((d) => {
          const day = slots.filter((s) => s.weekday === d);
          return (
            <div key={d} className={`rounded-xl border px-3 py-2 text-xs ${d === today ? 'border-teal-600 bg-teal-50' : 'border-slate-200'}`}>
              <div className="font-bold">{ar ? DAY_AR[d] : DAY_EN[d]}{d === today ? (ar ? ' (النهارده)' : ' (today)') : ''}</div>
              {day.length === 0 ? <div className="text-slate-400 mt-1">{ar ? 'إجازة' : 'Off'}</div> : day.map((s) => (
                <div key={s.id} className="mt-1" dir="ltr">{formatHM(s.start_time, lang)} - {formatHM(s.end_time, lang)}{s.overnight ? ' ☾' : ''}</div>
              ))}
            </div>
          );
        })}
      </div>
    </div>
  );
};
