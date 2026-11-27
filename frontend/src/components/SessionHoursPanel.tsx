import React, { useCallback, useEffect, useState } from 'react';
import { AlertTriangle } from 'lucide-react';
import { apiRequest } from '../api';
import { useApp } from '../context/AppContext';
import { formatDateTime } from '../dateFormat';

interface DayRow { user_id: number; name_ar: string; name_en: string; role: string; work_date: string; session_hours: number; manual_hours: number; overlap_hours: number; hours: number; has_overlap: boolean; sessions: number; open: boolean }
interface ReviewRow { id: number; user_id: number; name_ar: string; name_en: string; role: string; started_at: string; counted_end: string | null; counted_hours: number }

const toAr = (s: string) => s.replace(/\d/g, (d) => '٠١٢٣٤٥٦٧٨٩'[Number(d)]);
const fmtHours = (h: number, ar: boolean) =>
  ar
    ? toAr(`${Math.floor(h)}س ${String(Math.round((h % 1) * 60)).padStart(2, '0')}د`)
    : `${Math.floor(h)}h ${String(Math.round((h % 1) * 60)).padStart(2, '0')}m`;
const fmtDT = (v: string, ar: boolean) => formatDateTime(v, ar ? 'ar' : 'en', true);

/** Owner/manager: hours per person per day from sessions, and forgotten logouts waiting for a fix. */
export const SessionHoursPanel: React.FC<{ month: string }> = ({ month }) => {
  const { lang, notify, t } = useApp();
  const ar = lang === 'ar';
  const [days, setDays] = useState<DayRow[]>([]);
  const [review, setReview] = useState<ReviewRow[]>([]);
  const [editing, setEditing] = useState<number | null>(null);
  const [endAt, setEndAt] = useState('');
  const [reason, setReason] = useState('');

  const load = useCallback(async () => {
    try {
      const d = await apiRequest<{ days: DayRow[] }>(`/api/attendance/daily?month=${month}`);
      setDays(d.days);
      setReview(await apiRequest<ReviewRow[]>('/api/attendance/review'));
    } catch (e: any) {
      notify(e.message, 'error');
    }
  }, [month]);
  useEffect(() => { load(); }, [load]);

  const save = async (id: number) => {
    try {
      await apiRequest(`/api/sessions/${id}/correct`, { method: 'POST', body: JSON.stringify({ ended_at: endAt, reason }) });
      notify(ar ? 'تم تصحيح الانصراف' : 'Correction saved');
      setEditing(null); setEndAt(''); setReason('');
      load();
    } catch (e: any) {
      notify(e.message, 'error');
    }
  };

  const name = (r: { name_ar: string; name_en: string }) => (ar ? r.name_ar || r.name_en : r.name_en);
  return (
    <div className="space-y-5">
      {review.length > 0 && (
        <section className="bg-amber-50 border border-amber-200 rounded-2xl" aria-label={ar ? 'جلسات نسي أصحابها الخروج' : 'Forgotten logouts'}>
          <div className="p-4 flex items-center gap-2 font-bold text-sm text-amber-800">
            <AlertTriangle className="w-4 h-4" />{ar ? `${review.length} جلسة نسي صاحبها يسجل خروج` : `${review.length} forgotten logout(s) to fix`}
          </div>
          <ul className="divide-y divide-amber-100">
            {review.map((r) => (
              <li key={r.id} className="px-4 py-3 text-sm">
                <div className="flex items-center justify-between gap-3 flex-wrap">
                  <div>
                    <div className="font-semibold">{name(r)} <span className="text-xs font-normal text-slate-500">• {t(`role_${r.role}`)}</span></div>
                    <div className="text-[11px] text-slate-600">{ar ? 'دخل' : 'In'} {fmtDT(r.started_at, ar)} • {ar ? 'اتحسب له' : 'counted'} {fmtHours(r.counted_hours, ar)}</div>
                  </div>
                  <button className="px-3 py-1.5 rounded-lg bg-amber-600 text-white text-xs font-bold cursor-pointer" onClick={() => { setEditing(editing === r.id ? null : r.id); setEndAt(''); setReason(''); }}>
                    {ar ? 'تصحيح' : 'Correct'}
                  </button>
                </div>
                {editing === r.id && (
                  <div className="mt-3 grid gap-2 sm:grid-cols-3 items-end">
                    <label className="text-xs">{ar ? 'وقت الانصراف الصحيح' : 'Correct end time'}
                      <input type="datetime-local" value={endAt} onChange={(e) => setEndAt(e.target.value)} className="mt-1 w-full px-2 py-1.5 rounded-lg border border-slate-200 bg-white" />
                    </label>
                    <label className="text-xs">{ar ? 'السبب' : 'Reason'}
                      <input value={reason} onChange={(e) => setReason(e.target.value)} className="mt-1 w-full px-2 py-1.5 rounded-lg border border-slate-200 bg-white" />
                    </label>
                    <button disabled={!endAt || reason.trim().length < 3} onClick={() => save(r.id)} className="px-3 py-2 rounded-lg bg-teal-700 text-white text-xs font-bold disabled:opacity-40 cursor-pointer">
                      {ar ? 'حفظ التصحيح' : 'Save correction'}
                    </button>
                  </div>
                )}
              </li>
            ))}
          </ul>
        </section>
      )}
      <section className="bg-white rounded-2xl border border-slate-200 overflow-x-auto">
        <div className="p-4 border-b border-slate-100 font-bold text-sm">{ar ? 'ساعات كل موظف في اليوم' : 'Hours per person per day'}</div>
        <table className="w-full text-xs">
          <thead className="bg-slate-50 text-slate-500">
            <tr>
              <th scope="col" className="px-4 py-2 text-start">{ar ? 'اليوم' : 'Date'}</th>
              <th scope="col" className="px-4 py-2 text-start">{ar ? 'الموظف' : 'Employee'}</th>
              <th scope="col" className="px-4 py-2 text-end">{ar ? 'جلسات' : 'Sessions'}</th>
              <th scope="col" className="px-4 py-2 text-end">{ar ? 'حضور يدوي' : 'Manual'}</th>
              <th scope="col" className="px-4 py-2 text-end">{ar ? 'الإجمالي' : 'Total'}</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {days.map((d) => (
              <tr key={`${d.user_id}-${d.work_date}`}>
                <td className="px-4 py-2 font-semibold">{d.work_date}</td>
                <td className="px-4 py-2">{name(d)} <span className="text-slate-400">• {t(`role_${d.role}`)}</span></td>
                <td className="px-4 py-2 text-end">{d.sessions} ({fmtHours(d.session_hours, ar)})</td>
                <td className="px-4 py-2 text-end">
                  {d.manual_hours ? fmtHours(d.manual_hours, ar) : '-'}
                  {d.has_overlap && <span className="text-amber-700" title={ar ? 'الحضور اليدوي متداخل مع الجلسات ومتحسبش مرتين' : 'Manual time overlaps sessions and is not counted twice'}> ⚠ {ar ? 'تداخل' : 'overlap'}</span>}
                </td>
                <td className="px-4 py-2 text-end font-bold">{fmtHours(d.hours, ar)}{d.open ? (ar ? ' • شغال' : ' • on') : ''}</td>
              </tr>
            ))}
            {days.length === 0 && <tr><td colSpan={5} className="px-4 py-6 text-center text-slate-400">{ar ? 'مفيش ساعات الشهر ده' : 'No hours this month'}</td></tr>}
          </tbody>
        </table>
      </section>
    </div>
  );
};
