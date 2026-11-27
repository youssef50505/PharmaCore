import React, { useEffect, useState } from 'react';
import { formatNum } from '../i18n';
import { Clock, LogIn, LogOut } from 'lucide-react';
import { apiRequest } from '../api';
import { useApp } from '../context/AppContext';
import { OnNowPanel } from '../components/OnNowPanel';
import { LoadError } from '../components/LoadError';
import { SkeletonList } from '../components/Skeleton';
import { PayslipButton } from '../components/PayslipButton';
import { RotaCompare } from '../components/RotaCompare';
import { MyRota } from '../components/MyRota';
import { SessionHoursPanel } from '../components/SessionHoursPanel';
import { localIsoMonth } from '../localDate';

interface HoursData {
  month: string;
  total_hours: number;
  days_worked: number;
  checked_in_now: boolean;
  records: { id: number; work_date: string; check_in: string | null; check_out: string | null; hours: number; open: boolean; shift_name: string }[];
}

const DAY_AR: Record<string, string> = { Saturday: 'السبت', Sunday: 'الأحد', Monday: 'الاثنين', Tuesday: 'الثلاثاء', Wednesday: 'الأربعاء', Thursday: 'الخميس', Friday: 'الجمعة' };
const dayAr = (v: string) => (v || 'Friday').split(',').map((p) => DAY_AR[p.trim()] || p.trim()).join('، ');
const fmtTime = (v: string | null, ar: boolean) =>
  v ? new Date(v).toLocaleTimeString(ar ? 'ar-EG' : 'en-GB', { hour: '2-digit', minute: '2-digit' }) : '-';
const toAr = (s: string) => s.replace(/\d/g, (d) => '٠١٢٣٤٥٦٧٨٩'[Number(d)]);
const fmtHours = (h: number, ar: boolean) =>
  ar
    ? toAr(`${Math.floor(h)}س ${String(Math.round((h % 1) * 60)).padStart(2, '0')}د`)
    : `${Math.floor(h)}h ${String(Math.round((h % 1) * 60)).padStart(2, '0')}m`;
const SCHEDULE_AR: [RegExp, string][] = [[/^Full Day/, 'دوام كامل'], [/^Morning/, 'صباحي'], [/^Evening/, 'مسائي']];
const scheduleLabel = (v: string, ar: boolean) => {
  if (!ar) return v;
  for (const [re, arWord] of SCHEDULE_AR) if (re.test(v)) return v.replace(re, arWord);
  return v;
};

export const HoursPage: React.FC = () => {
  const { lang, user, notify, t } = useApp();
  const ar = lang === 'ar';
  const [month, setMonth] = useState(() => localIsoMonth());
  const [data, setData] = useState<HoursData | null>(null);
  const [report, setReport] = useState<any>(null);
  const canReport = !!user?.permissions?.view_staff;

  const [err, setErr] = useState('');
  const [loading, setLoading] = useState(true);
  const [tick, setTick] = useState(0);
  const retry = () => { setErr(''); setTick((t) => t + 1); };
  const load = async (signal?: AbortSignal) => {
    try {
      setErr('');
      setData(await apiRequest<HoursData>(`/api/attendance/me?month=${month}`, { signal }));
    } catch (e: any) {
      if (e?.name === 'AbortError') return;
      setErr(e?.message || 'تعذر تحميل البيانات');
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  };
  useEffect(() => {
    // changing the month or leaving the screen cancels the older requests, so a late answer cannot show the wrong month
    const ctl = new AbortController();
    load(ctl.signal);
    if (canReport) apiRequest<any>(`/api/attendance/report?month=${month}`, { signal: ctl.signal }).then(setReport).catch((e) => { if (e?.name !== 'AbortError') setReport(null); });
    return () => ctl.abort();
  }, [month, canReport, tick]);

  const toggle = async () => {
    try {
      await apiRequest('/api/attendance/toggle', { method: 'POST' });
      load();
    } catch (e: any) {
      notify(e.message, 'error');
    }
  };

  return (
    <div className="space-y-5 max-w-5xl">
      {err && <LoadError onRetry={retry} />}
      {!err && loading && !data && <SkeletonList label={ar ? 'جاري تحميل ساعاتك' : 'Loading your hours'} />}
      <div className="flex items-center justify-between flex-wrap gap-3">
        <div>
          <h3 className="font-bold text-slate-900 flex items-center gap-2"><Clock className="w-5 h-5 text-teal-700" />{ar ? 'ساعات عملي' : 'My Hours'}</h3>
          <p className="text-xs text-slate-500">{user ? `${user.username} • ${t(`role_${user.role}`)}` : ''}</p>
        </div>
<div className="flex items-center flex-wrap gap-2 max-w-full">
          {user?.role === 'admin' && <PayslipButton month={month} />}
                  <input type="month" aria-label={ar ? 'الشهر' : 'Month'} value={month} onChange={(e) => setMonth(e.target.value)} className="min-w-0 max-w-full px-3 py-2 rounded-xl border border-slate-200 text-sm" />
        </div>
      </div>

      <MyRota />

      {canReport && <OnNowPanel />}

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
          <div className="text-2xl font-extrabold text-slate-900 mt-1">{fmtHours(data?.total_hours || 0, ar)}</div>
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
              <th scope="col" className="px-4 py-2.5 text-start">{ar ? 'اليوم' : 'Date'}</th>
              <th scope="col" className="px-4 py-2.5 text-start">{ar ? 'حضور' : 'In'}</th>
              <th scope="col" className="px-4 py-2.5 text-start">{ar ? 'انصراف' : 'Out'}</th>
              <th scope="col" className="px-4 py-2.5 text-end">{ar ? 'الساعات' : 'Hours'}</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100 text-xs">
            {(data?.records || []).map((r) => (
              <tr key={r.id}>
                <td className="px-4 py-2.5 font-semibold">{r.work_date}</td>
                <td className="px-4 py-2.5 font-mono">{fmtTime(r.check_in, ar)}</td>
                <td className="px-4 py-2.5 font-mono">{r.open ? (ar ? 'شغال الآن' : 'Working now') : fmtTime(r.check_out, ar)}</td>
                <td className="px-4 py-2.5 text-end font-bold">{fmtHours(r.hours, ar)}</td>
              </tr>
            ))}
            {data && data.records.length === 0 && (
              <tr><td colSpan={4} className="px-4 py-6 text-center text-slate-500">{ar ? 'مفيش تسجيلات الشهر ده' : 'No records this month'}</td></tr>
            )}
          </tbody>
        </table>
      </div>
      {canReport && <SessionHoursPanel month={month} />}
      {user?.role === 'admin' && <RotaCompare month={month} />}
      {canReport && report && (
        <div className="bg-white rounded-2xl border border-slate-200 overflow-x-auto">
          <div className="p-4 border-b border-slate-100">
            <div className="font-bold text-sm">{ar ? 'تقرير الحضور: التأخير والغياب والإضافي' : 'Attendance report: lateness, absence and overtime'}</div>
            <div className="text-[11px] text-slate-500">{ar ? `سماح ${report.grace_minutes} دقيقة، الإجازة الأسبوعية لكل موظف تحت اسمه` : `${report.grace_minutes} min grace, each employee's weekly day off shows under his name`}</div>
          </div>
          <table className="w-full text-xs">
            <thead className="bg-slate-50 text-slate-500">
              <tr>
                <th scope="col" className="px-4 py-2 text-start">{ar ? 'الموظف' : 'Employee'}</th>
                <th scope="col" className="px-4 py-2 text-start">{ar ? 'الدوام' : 'Schedule'}</th>
                <th scope="col" className="px-4 py-2 text-end">{ar ? 'أيام' : 'Days'}</th>
                <th scope="col" className="px-4 py-2 text-end">{ar ? 'ساعات' : 'Hours'}</th>
                <th scope="col" className="px-4 py-2 text-end">{ar ? 'تأخير' : 'Late'}</th>
                <th scope="col" className="px-4 py-2 text-end">{ar ? 'انصراف مبكر' : 'Early leave'}</th>
                <th scope="col" className="px-4 py-2 text-end">{ar ? 'إضافي' : 'Overtime'}</th>
                <th scope="col" className="px-4 py-2 text-end">{ar ? 'إجازات' : 'Leave'}</th>
                <th scope="col" className="px-4 py-2 text-end">{ar ? 'غياب' : 'Absent'}</th>
                {report.employees.some((e: any) => e.total_pay !== undefined) && <th scope="col" className="px-4 py-2 text-end">{ar ? 'المرتب' : 'Pay'}</th>}
                {report.employees.some((e: any) => e.advance_deduction !== undefined) && <th scope="col" className="px-4 py-2 text-end">{ar ? 'خصم سلف' : 'Advance'}</th>}
                {report.employees.some((e: any) => e.pay_after_advances !== undefined) && <th scope="col" className="px-4 py-2 text-end">{ar ? 'الصافي بعد السلف' : 'Net after advances'}</th>}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {report.employees.map((e: any) => (
                <tr key={e.user_id} title={e.absent_days.join(', ')}>
                  <td className="px-4 py-2 font-semibold">
                    {ar ? e.name_ar : e.name_en}
                    <div className="text-[10px] font-normal text-slate-500">{ar ? `الإجازة: ${dayAr(e.weekly_off)}` : `Off: ${e.weekly_off}`}</div>
                  </td>
                  <td className="px-4 py-2 text-slate-500">{e.schedule_known ? scheduleLabel(e.schedule, ar) : (ar ? 'غير محدد' : 'not set')}</td>
                  <td className="px-4 py-2 text-end">
                    {e.days_worked}
                    {e.unclosed_days?.length > 0 && (
                      <span className="text-amber-600" title={(ar ? 'أيام بدون تسجيل انصراف: ' : 'Days missing checkout: ') + e.unclosed_days.join(', ')}> ⚠{e.unclosed_days.length}</span>
                    )}
                  </td>
                  <td className="px-4 py-2 text-end">{fmtHours(e.hours, ar)}</td>
                  <td className={`px-4 py-2 text-end ${e.late_count ? 'text-amber-700 font-bold' : ''}`}>{e.late_count ? `${e.late_count} (${e.late_minutes}${ar ? 'د' : 'm'})` : '-'}</td>
                  <td className={`px-4 py-2 text-end ${e.early_leave_count ? 'text-amber-700 font-bold' : ''}`}>{e.early_leave_count ? `${e.early_leave_count} (${e.early_leave_minutes}${ar ? 'د' : 'm'})` : '-'}</td>
                  <td className={`px-4 py-2 text-end ${e.overtime_count ? 'text-emerald-700 font-bold' : ''}`} title={(e.overtime_days || []).map((d: any) => `${d.date}: ${d.minutes}m`).join(', ')}>{e.schedule_known && e.overtime_count ? `${e.overtime_count} (${e.overtime_minutes}${ar ? 'د' : 'm'})` : '-'}</td>
                  <td className={`px-4 py-2 text-end ${e.leave_count || e.permission_count ? 'text-sky-700 font-bold' : ''}`} title={[...(e.leave_days || []).map((d: any) => `${d.date}: ${d.kind}`), ...(e.permission_days || []).map((d: any) => `${d.date}: ${ar ? 'إذن' : 'permission'} ${d.hours}h`)].join(', ')}>
                    {e.leave_count ? e.leave_count : ''}{e.leave_count && e.permission_count ? ' + ' : ''}{e.permission_count ? `${ar ? 'إذن' : 'perm'} ${e.permission_hours}${ar ? 'س' : 'h'}` : ''}{!e.leave_count && !e.permission_count ? '-' : ''}
                  </td>
                  <td className={`px-4 py-2 text-end ${e.absent_count ? 'text-rose-700 font-bold' : ''}`}>{e.schedule_known ? e.absent_count : '-'}</td>
                  {e.total_pay !== undefined && (
                    <td className="px-4 py-2 text-end font-semibold whitespace-nowrap" title={`${ar ? 'أساسي' : 'regular'}: ${e.regular_pay} + ${ar ? 'إضافي' : 'overtime'}: ${e.overtime_pay} (${e.overtime_paid_hours}${ar ? 'س' : 'h'} × ${e.overtime_multiplier})`}>
                      {formatNum(e.total_pay, lang)}
                      {e.overtime_paid_hours > 0 && <div className="text-[10px] font-normal text-emerald-700">+{formatNum(e.overtime_pay, lang, 2)} {ar ? 'إضافي' : 'OT'}</div>}
                      {e.month_sales !== undefined && <div className="text-[10px] font-normal text-slate-500">{ar ? 'مبيعات الشهر' : 'Month sales'}: {formatNum(e.month_sales, lang)}</div>}
                      {e.bonus_amount !== undefined && (
                        <div className="text-[10px] font-normal text-violet-700 flex items-center justify-end gap-1">
                          <span>{ar ? 'بونص' : 'Bonus'}</span>
                          <input
                            type="number" min={0} step={50}
                            aria-label={`${ar ? 'بونص' : 'Bonus'} ${ar ? e.name_ar : e.name_en}`}
                            defaultValue={e.bonus_amount || ''}
                            placeholder="0"
                            title={e.bonus_note || (ar ? 'بونص اختياري في آخر الشهر' : 'Optional month-end bonus')}
                            onBlur={async (ev) => {
                              const v = ev.target.value === '' ? 0 : Number(ev.target.value);
                              if (v === (e.bonus_amount || 0)) return;
                              try {
                                await apiRequest('/api/payroll/bonus', { method: 'PUT', body: JSON.stringify({ user_id: e.user_id, month, amount: v, note: e.bonus_note || '' }) });
                                apiRequest<any>(`/api/attendance/report?month=${month}`).then(setReport).catch(() => {});
                              } catch (err: any) {
                                alert(err.message);
                              }
                            }}
                            className="w-16 px-1 py-0.5 rounded border border-slate-200 text-end"
                          />
                        </div>
                      )}
                    </td>
                  )}
                  {e.advance_deduction !== undefined && (
                    <td className={`px-4 py-2 text-end whitespace-nowrap ${e.advance_deduction ? 'text-rose-700 font-semibold' : 'text-slate-500'}`} title={e.advance_outstanding ? `${ar ? 'المتبقي' : 'Outstanding'}: ${e.advance_outstanding}` : ''}>
                      {e.advance_deduction ? `-${formatNum(e.advance_deduction, lang)}` : '-'}
                      {e.advance_outstanding > 0 && <div className="text-[10px] font-normal text-slate-500">{ar ? 'متبقي' : 'left'} {formatNum(e.advance_outstanding, lang)}</div>}
                    </td>
                  )}
                  {e.pay_after_advances !== undefined && (
                    <td className="px-4 py-2 text-end font-bold whitespace-nowrap">{formatNum(e.pay_after_advances, lang)}</td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
};
