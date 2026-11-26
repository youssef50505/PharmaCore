import React, { useEffect, useState } from 'react';
import { Clock, LogIn, LogOut } from 'lucide-react';
import { apiRequest } from '../api';
import { useApp } from '../context/AppContext';

interface HoursData {
  month: string;
  total_hours: number;
  days_worked: number;
  checked_in_now: boolean;
  records: { id: number; work_date: string; check_in: string | null; check_out: string | null; hours: number; open: boolean; shift_name: string }[];
}

const fmtTime = (v: string | null) => (v ? new Date(v).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : '-');
const fmtHours = (h: number) => `${Math.floor(h)}h ${String(Math.round((h % 1) * 60)).padStart(2, '0')}m`;

export const HoursPage: React.FC = () => {
  const { lang, user, notify, t } = useApp();
  const ar = lang === 'ar';
  const [month, setMonth] = useState(() => new Date().toISOString().slice(0, 7));
  const [data, setData] = useState<HoursData | null>(null);

  const load = async () => {
    try {
      setData(await apiRequest<HoursData>(`/api/attendance/me?month=${month}`));
    } catch (e: any) {
      notify(e.message, 'error');
    }
  };
  useEffect(() => {
    load();
  }, [month]);

  const toggle = async () => {
    try {
      await apiRequest('/api/attendance/toggle', { method: 'POST' });
      load();
    } catch (e: any) {
      notify(e.message, 'error');
    }
  };

  return (
    <div className="space-y-5 max-w-3xl">
      <div className="flex items-center justify-between flex-wrap gap-3">
        <div>
          <h3 className="font-bold text-slate-900 flex items-center gap-2"><Clock className="w-5 h-5 text-teal-700" />{ar ? 'ساعات عملي' : 'My Hours'}</h3>
          <p className="text-xs text-slate-500">{user ? `${user.username} • ${t(`role_${user.role}`)}` : ''}</p>
        </div>
        <input type="month" value={month} onChange={(e) => setMonth(e.target.value)} className="px-3 py-2 rounded-xl border border-slate-200 text-sm" />
      </div>

      <button
        onClick={toggle}
        className={`w-full py-4 rounded-2xl text-white font-bold text-base flex items-center justify-center gap-2 cursor-pointer ${data?.checked_in_now ? 'bg-rose-600 hover:bg-rose-700' : 'bg-teal-700 hover:bg-teal-800'}`}
      >
        {data?.checked_in_now ? <LogOut className="w-5 h-5" /> : <LogIn className="w-5 h-5" />}
        {data?.checked_in_now ? (ar ? 'تسجيل انصراف' : 'Check out') : ar ? 'تسجيل حضور' : 'Check in'}
      </button>

      <div className="grid grid-cols-2 gap-4">
        <div className="bg-white p-4 rounded-2xl border border-slate-200">
          <div className="text-xs text-slate-500">{ar ? 'إجمالي الساعات هذا الشهر' : 'Total hours this month'}</div>
          <div className="text-2xl font-extrabold text-slate-900 mt-1">{fmtHours(data?.total_hours || 0)}</div>
        </div>
        <div className="bg-white p-4 rounded-2xl border border-slate-200">
          <div className="text-xs text-slate-500">{ar ? 'أيام العمل' : 'Days worked'}</div>
          <div className="text-2xl font-extrabold text-slate-900 mt-1">{data?.days_worked || 0}</div>
        </div>
      </div>

      <div className="bg-white rounded-2xl border border-slate-200 overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="bg-slate-50 text-xs text-slate-500">
            <tr>
              <th className="px-4 py-2.5 text-start">{ar ? 'اليوم' : 'Date'}</th>
              <th className="px-4 py-2.5 text-start">{ar ? 'حضور' : 'In'}</th>
              <th className="px-4 py-2.5 text-start">{ar ? 'انصراف' : 'Out'}</th>
              <th className="px-4 py-2.5 text-end">{ar ? 'الساعات' : 'Hours'}</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100 text-xs">
            {(data?.records || []).map((r) => (
              <tr key={r.id}>
                <td className="px-4 py-2.5 font-semibold">{r.work_date}</td>
                <td className="px-4 py-2.5 font-mono">{fmtTime(r.check_in)}</td>
                <td className="px-4 py-2.5 font-mono">{r.open ? (ar ? 'شغال الآن' : 'Working now') : fmtTime(r.check_out)}</td>
                <td className="px-4 py-2.5 text-end font-bold">{fmtHours(r.hours)}</td>
              </tr>
            ))}
            {data && data.records.length === 0 && (
              <tr><td colSpan={4} className="px-4 py-6 text-center text-slate-400">{ar ? 'مفيش تسجيلات الشهر ده' : 'No records this month'}</td></tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
};
