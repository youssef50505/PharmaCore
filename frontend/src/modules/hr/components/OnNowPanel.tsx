import React, { useCallback, useEffect, useState } from 'react';
import { Users } from 'lucide-react';
import { apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { formatNum } from '@/shared/i18n/i18n';

interface OnNowItem {
  user_id: number;
  name_ar: string;
  name_en: string;
  role: string;
  source: 'session' | 'manual';
  started_at: string;
  minutes_so_far: number;
  idle_minutes: number | null;
}
interface OnNowData { mode: boolean; count: number; on_now: OnNowItem[]; server_time: string }

const fmtTime = (v: string, ar: boolean) => new Date(v).toLocaleTimeString(ar ? 'ar-EG' : 'en-GB', { hour: '2-digit', minute: '2-digit' });
const toAr = (s: string) => s.replace(/\d/g, (d) => '٠١٢٣٤٥٦٧٨٩'[Number(d)]);
const fmtMin = (m: number, ar: boolean) => { const v = `${Math.floor(m / 60)}${ar ? 'س' : 'h'} ${String(m % 60).padStart(2, '0')}${ar ? 'د' : 'm'}`; return ar ? toAr(v) : v; };

/** Live "who is working now" list for the owner / shift manager. Refreshes every 30 seconds. */
export const OnNowPanel: React.FC = () => {
  const { lang, t } = useApp();
  const ar = lang === 'ar';
  const [data, setData] = useState<OnNowData | null>(null);

  const load = useCallback(async () => {
    try {
      setData(await apiRequest<OnNowData>('/api/attendance/on-now'));
    } catch {
      setData(null);
    }
  }, []);
  useEffect(() => {
    load();
    const id = setInterval(load, 30000);
    return () => clearInterval(id);
  }, [load]);

  if (!data) return null;
  return (
    <section className="bg-white rounded-2xl border border-slate-200" aria-label={ar ? 'مين شغال دلوقتي' : 'Who is on now'}>
      <div className="p-4 border-b border-slate-100 flex items-center justify-between">
        <div className="font-bold text-sm flex items-center gap-2">
          <Users className="w-4 h-4 text-teal-700" />
          {ar ? 'مين شغال دلوقتي' : 'Who is on now'}
          <span className="px-2 py-0.5 rounded-full bg-emerald-50 text-emerald-700 text-xs">{formatNum(data.count, ar ? 'ar' : 'en')}</span>
        </div>
        <div className="text-[11px] text-slate-500">{data.mode ? (ar ? 'الحضور من تسجيل الدخول' : 'Attendance from logins') : (ar ? 'الحضور اليدوي' : 'Manual attendance')}</div>
      </div>
      {data.on_now.length === 0 ? (
        <div className="p-6 text-center text-sm text-slate-400">{ar ? 'مفيش حد شغال دلوقتي' : 'Nobody is working right now'}</div>
      ) : (
        <ul className="divide-y divide-slate-100">
          {data.on_now.map((p) => (
            <li key={`${p.source}-${p.user_id}`} className="px-4 py-3 flex items-center justify-between gap-3 text-sm">
              <div className="flex items-center gap-3 min-w-0">
                <span className={`w-2.5 h-2.5 rounded-full shrink-0 ${p.idle_minutes != null && p.idle_minutes >= 5 ? 'bg-amber-400' : 'bg-emerald-500'}`} aria-hidden />
                <div className="min-w-0">
                  <div className="font-semibold truncate">{ar ? p.name_ar || p.name_en : p.name_en}</div>
                  <div className="text-[11px] text-slate-500">{t(`role_${p.role}`)} • {ar ? 'من' : 'since'} {fmtTime(p.started_at, ar)}</div>
                </div>
              </div>
              <div className="flex items-center gap-2 shrink-0">
                {p.source === 'manual' && <span className="px-2 py-0.5 rounded-full bg-slate-100 text-slate-600 text-[10px]">{ar ? 'حضور يدوي' : 'manual check-in'}</span>}
                <span className="font-bold tabular-nums">{fmtMin(p.minutes_so_far, ar)}</span>
              </div>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
};
