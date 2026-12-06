import React, { useEffect, useState } from 'react';
import { formatNum, type Lang } from '@/shared/i18n/i18n';
import { Clock, LogIn, LogOut, Lock } from 'lucide-react';
import { apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { formatDate, formatHoursMin, formatTime } from '@/shared/i18n/dateFormat';
import { OnNowPanel } from '@/modules/hr/components/OnNowPanel';
import { LoadError } from '@/shared/ui/LoadError';
import { SkeletonList } from '@/shared/ui/Skeleton';
import { PayslipButton } from '@/modules/hr/components/PayslipButton';
import { RotaCompare } from '@/modules/hr/components/RotaCompare';
import { MyRota } from '@/modules/hr/components/MyRota';
import { SessionHoursPanel } from '@/modules/hr/components/SessionHoursPanel';
import { localIsoMonth } from '@/shared/i18n/localDate';
import { parseMoney } from '@/shared/lib/countInput';
import { isOwnerRole } from '@/shared/lib/roles';

interface HoursData {
  month: string;
  total_hours: number;
  days_worked: number;
  checked_in_now: boolean;
  records: { id: number; work_date: string; check_in: string | null; check_out: string | null; hours: number; open: boolean; shift_name: string }[];
}

const DAY_AR: Record<string, string> = { Saturday: 'السبت', Sunday: 'الأحد', Monday: 'الاثنين', Tuesday: 'الثلاثاء', Wednesday: 'الأربعاء', Thursday: 'الخميس', Friday: 'الجمعة' };
const dayAr = (v: string) => (v || 'Friday').split(',').map((p) => DAY_AR[p.trim()] || p.trim()).join('، ');
const SCHEDULE_AR: [RegExp, string][] = [[/^Full Day/, 'دوام كامل'], [/^Morning/, 'صباحي'], [/^Evening/, 'مسائي']];
const scheduleLabel = (v: string, ar: boolean) => {
  if (!ar) return v;
  for (const [re, arWord] of SCHEDULE_AR) if (re.test(v)) return v.replace(re, arWord);
  return v;
};

/** The absence deduction's derivation, so an accountant can check it without asking anyone: the month's length,
 *  how many days were rostered, which roster said so, the day rate, the days counted and the money. */
const absenceTitle = (e: any, ar: boolean, lang: Lang): string => {
  const source = e.absence_source === 'rota' ? (ar ? 'الروتا' : 'the rota') : (ar ? 'الدوام الأسبوعي' : 'the weekly pattern');
  return [
    ar ? `أيام الشهر: ${formatNum(e.absence_days_in_month, lang)}` : `Days in month: ${formatNum(e.absence_days_in_month, lang)}`,
    ar ? `أيام الدوام: ${formatNum(e.absence_rostered_days, lang)} (${source})` : `Rostered days: ${formatNum(e.absence_rostered_days, lang)} (${source})`,
    ar ? `سعر اليوم: ${formatNum(e.absence_day_rate, lang, 2)}` : `Day rate: ${formatNum(e.absence_day_rate, lang, 2)}`,
    ar ? `أيام غياب: ${formatNum(e.absence_absent_days, lang)}` : `Days absent: ${formatNum(e.absence_absent_days, lang)}`,
    ar ? `الخصم: ${formatNum(e.absence_deduction, lang, 2)}` : `Deduction: ${formatNum(e.absence_deduction, lang, 2)}`,
  ].join(' · ');
};

export const HoursPage: React.FC = () => {
  const { lang, user, notify, t } = useApp();
  const ar = lang === 'ar';
  const [month, setMonth] = useState(() => localIsoMonth());
  const [data, setData] = useState<HoursData | null>(null);
  const [report, setReport] = useState<any>(null);
  // a locked month shows the numbers frozen at lock time; the owner can switch to the live numbers
  const [live, setLive] = useState(false);
  const reportUrl = `/api/attendance/report?month=${month}${live ? '&live=true' : ''}`;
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
    if (canReport) apiRequest<any>(reportUrl, { signal: ctl.signal }).then(setReport).catch((e) => { if (e?.name !== 'AbortError') setReport(null); });
    return () => ctl.abort();
  }, [month, canReport, tick, live]);

  const toggle = async () => {
    try {
      await apiRequest('/api/attendance/toggle', { method: 'POST' });
      load();
    } catch (e: any) {
      notify(e.message, 'error');
    }
  };

  // The payroll run page sends the owner here to lock the month before paying; without this
  // control the flow dead-ends. Locking freezes the month's numbers; unlocking needs a written
  // reason and lands in the audit log.
  const isOwner = isOwnerRole(user?.role);
  const lockMonth = async () => {
    if (!window.confirm(ar ? `قفل مرتبات شهر ${month}؟ الأرقام هتتثبت، وبعدها تصرف المرتبات من صفحة صرف المرتبات.` : `Lock payroll for ${month}? The numbers freeze, then the month can be paid from the payroll run page.`)) return;
    try {
      await apiRequest('/api/payroll/lock', { method: 'POST', body: JSON.stringify({ month, note: '' }) });
      notify(ar ? 'اتقفل شهر المرتبات.' : 'Payroll month locked.', 'success');
      setTick((t) => t + 1);
    } catch (e: any) {
      notify(e?.code === 'month_not_finished'
        ? (ar ? 'الشهر ده لسه ما خلصش: اقفل شهر خلص بس.' : 'This month is not over yet: only a finished month can be locked.')
        : e?.code === 'payroll_month_locked'
          ? (ar ? 'الشهر ده متقفل قبل كده.' : 'This month is already locked.')
          : (e?.message || (ar ? 'تعذر قفل الشهر' : 'Could not lock the month')), 'error');
    }
  };
  const unlockMonth = async () => {
    const note = window.prompt(ar ? 'سبب فك القفل (إجباري، وبيتحفظ في سجل التدقيق):' : 'Reason for unlocking (required, saved in the audit log):');
    if (!note || !note.trim()) return;
    try {
      await apiRequest('/api/payroll/unlock', { method: 'POST', body: JSON.stringify({ month, note: note.trim() }) });
      notify(ar ? 'اتفتح قفل شهر المرتبات.' : 'Payroll month unlocked.', 'success');
      setTick((t) => t + 1);
    } catch (e: any) {
      notify(e?.code === 'not_locked'
        ? (ar ? 'الشهر ده مش متقفل أصلاً.' : 'This month is not locked.')
        : (e?.message || (ar ? 'تعذر فك القفل' : 'Could not unlock the month')), 'error');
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
          {isOwnerRole(user?.role) && <PayslipButton month={month} />}
                  <input type="month" aria-label={ar ? 'الشهر' : 'Month'} value={month} onChange={(e) => { setMonth(e.target.value); setLive(false); }} className="min-w-0 max-w-full px-3 py-2 rounded-xl border border-slate-200 text-sm" />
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
          <div className="text-2xl font-extrabold text-slate-900 mt-1">{formatHoursMin(data?.total_hours || 0, lang)}</div>
        </div>
        <div className="bg-white p-4 rounded-2xl border border-slate-200">
          <div className="text-xs text-slate-500">{ar ? 'أيام العمل' : 'Days worked'}</div>
          <div className="text-2xl font-extrabold text-slate-900 mt-1">{formatNum(data?.days_worked || 0, lang)}</div>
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
                <td className="px-4 py-2.5 font-semibold">{formatDate(r.work_date, lang)}</td>
                <td className="px-4 py-2.5 font-mono">{formatTime(r.check_in, lang)}</td>
                <td className="px-4 py-2.5 font-mono">{r.open ? (ar ? 'شغال الآن' : 'Working now') : formatTime(r.check_out, lang)}</td>
                <td className="px-4 py-2.5 text-end font-bold">{formatHoursMin(r.hours, lang)}</td>
              </tr>
            ))}
            {data && data.records.length === 0 && (
              <tr><td colSpan={4} className="px-4 py-6 text-center text-slate-500">{ar ? 'مفيش تسجيلات الشهر ده' : 'No records this month'}</td></tr>
            )}
          </tbody>
        </table>
      </div>
      {canReport && <SessionHoursPanel month={month} />}
      {isOwnerRole(user?.role) && <RotaCompare month={month} />}
      {canReport && report && (
        <div className="bg-white rounded-2xl border border-slate-200 overflow-x-auto">
          <div className="p-4 border-b border-slate-100">
            <div className="font-bold text-sm">{ar ? 'تقرير الحضور: التأخير والغياب والإضافي' : 'Attendance report: lateness, absence and overtime'}</div>
            <div className="text-[11px] text-slate-500">{ar ? `سماح ${formatNum(report.grace_minutes, lang)} دقيقة، الإجازة الأسبوعية لكل موظف تحت اسمه` : `${report.grace_minutes} min grace, each employee's weekly day off shows under his name`}</div>
            {report.locked && (
              <div className="mt-2 flex flex-wrap items-center gap-2 rounded-lg bg-amber-50 border border-amber-200 px-3 py-2 text-[11px] text-amber-900">
                <Lock className="w-4 h-4 shrink-0" aria-hidden="true" />
                <span className="font-bold">{live
                  ? (ar ? 'الشهر مقفول: بتشوف الأرقام الحالية وممكن تختلف عن اللي اتثبتت وقت القفل' : 'Month locked: showing live numbers, they may differ from the ones frozen at lock time')
                  : (ar ? 'الشهر مقفول: دي الأرقام اللي اتثبتت وقت القفل' : 'Month locked: these are the numbers frozen at lock time')}</span>
                <button type="button" onClick={() => setLive((v) => !v)} className="ms-auto px-2 py-1 min-h-8 rounded-md border border-amber-300 bg-white font-bold cursor-pointer">
                  {live ? (ar ? 'عرض الأرقام المثبتة' : 'Show frozen numbers') : (ar ? 'عرض الأرقام الحالية' : 'Show live numbers')}
                </button>
                {isOwner && (
                  <button type="button" onClick={unlockMonth} className="px-2 py-1 min-h-8 rounded-md border border-amber-300 bg-white font-bold cursor-pointer">
                    {ar ? 'فك قفل الشهر' : 'Unlock payroll month'}
                  </button>
                )}
              </div>
            )}
            {!report.locked && isOwner && (
              <div className="mt-2 flex flex-wrap items-center gap-2">
                <button type="button" onClick={lockMonth} className="px-3 py-1.5 min-h-8 rounded-lg bg-teal-700 text-white text-[11px] font-bold cursor-pointer">
                  {ar ? 'قفل شهر المرتبات' : 'Lock payroll month'}
                </button>
                <span className="text-[11px] text-slate-500">{ar ? 'القفل بيثبت الأرقام وبيفتح صرف المرتبات للشهر ده' : 'Locking freezes the numbers and opens payroll payment for this month'}</span>
              </div>
            )}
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
                <tr key={e.user_id} title={e.absent_days.map((d: string) => formatDate(d, lang)).join(', ')}>
                  <td className="px-4 py-2 font-semibold">
                    {ar ? e.name_ar : e.name_en}
                    <div className="text-[10px] font-normal text-slate-500">{ar ? `الإجازة: ${dayAr(e.weekly_off)}` : `Off: ${e.weekly_off}`}</div>
                  </td>
                  <td className="px-4 py-2 text-slate-500">{e.schedule_known ? scheduleLabel(e.schedule, ar) : (ar ? 'غير محدد' : 'not set')}</td>
                  <td className="px-4 py-2 text-end">
                    {formatNum(e.days_worked, lang)}
                    {e.unclosed_days?.length > 0 && (
                      <span className="text-amber-600" title={(ar ? 'أيام بدون تسجيل انصراف: ' : 'Days missing checkout: ') + e.unclosed_days.join(', ')}> ⚠{formatNum(e.unclosed_days.length, lang)}</span>
                    )}
                  </td>
                  <td className="px-4 py-2 text-end">{formatHoursMin(e.hours, lang)}</td>
                  <td className={`px-4 py-2 text-end ${e.late_count ? 'text-amber-700 font-bold' : ''}`}>{e.late_count ? `${formatNum(e.late_count, lang)} (${formatNum(e.late_minutes, lang)}${ar ? 'د' : 'm'})` : '-'}</td>
                  <td className={`px-4 py-2 text-end ${e.early_leave_count ? 'text-amber-700 font-bold' : ''}`}>{e.early_leave_count ? `${formatNum(e.early_leave_count, lang)} (${formatNum(e.early_leave_minutes, lang)}${ar ? 'د' : 'm'})` : '-'}</td>
                  <td className={`px-4 py-2 text-end ${e.overtime_count ? 'text-emerald-700 font-bold' : ''}`} title={(e.overtime_days || []).map((d: any) => `${formatDate(d.date, lang)}: ${formatNum(d.minutes, lang)}${ar ? 'د' : 'm'}`).join(', ')}>{e.schedule_known && e.overtime_count ? `${formatNum(e.overtime_count, lang)} (${formatNum(e.overtime_minutes, lang)}${ar ? 'د' : 'm'})` : '-'}</td>
                  <td className={`px-4 py-2 text-end ${e.leave_count || e.permission_count ? 'text-sky-700 font-bold' : ''}`} title={[...(e.leave_days || []).map((d: any) => `${formatDate(d.date, lang)}: ${d.kind}`), ...(e.permission_days || []).map((d: any) => `${formatDate(d.date, lang)}: ${ar ? 'إذن' : 'permission'} ${formatNum(d.hours, lang)}${ar ? 'س' : 'h'}`)].join(', ')}>
                    {e.leave_count ? formatNum(e.leave_count, lang) : ''}{e.leave_count && e.permission_count ? ' + ' : ''}{e.permission_count ? `${ar ? 'إذن' : 'perm'} ${formatNum(e.permission_hours, lang)}${ar ? 'س' : 'h'}` : ''}{!e.leave_count && !e.permission_count ? '-' : ''}
                  </td>
                  <td className={`px-4 py-2 text-end ${e.absent_count ? 'text-rose-700 font-bold' : ''}`}>
                    {e.schedule_known ? formatNum(e.absent_count, lang) : '-'}
                    {e.absence_deduction > 0 ? (
                      // the money, and the arithmetic behind it: days counted x the day rate the month gives.
                      // The derivation opens on hover and on focus, so it is readable on a touch screen too and
                      // can be photographed for the accountant - a native title tooltip is browser chrome.
                      <div
                        className="relative inline-block group text-[10px] font-normal whitespace-nowrap"
                        tabIndex={0}
                        title={absenceTitle(e, ar, lang)}
                        data-testid={`absence-deduction-${e.user_id}`}
                      >
                        -{formatNum(e.absence_deduction, lang, 2)}
                        <div
                          className="hidden group-hover:block group-focus:block absolute z-30 end-0 top-full mt-1 w-60 rounded-lg bg-slate-900 text-white text-[10px] leading-4 p-2 text-start font-normal whitespace-normal shadow-lg"
                          data-testid={`absence-derivation-${e.user_id}`}
                        >
                          {absenceTitle(e, ar, lang)}
                        </div>
                      </div>
                    ) : e.absence_pay > 0 ? (
                      <div className="text-[10px] font-normal">{formatNum(e.absence_pay, lang, 2)}</div>
                    ) : null}
                    {e.absence_source ? (
                      <div className="text-[9px] font-normal text-slate-400 whitespace-nowrap" data-testid={`absence-source-${e.user_id}`}>
                        {e.absence_source === 'rota' ? (ar ? 'روتا' : 'rota') : (ar ? 'أسبوعي' : 'weekly')}
                      </div>
                    ) : null}
                  </td>
                  {e.total_pay !== undefined && (
                    <td className="px-4 py-2 text-end font-semibold whitespace-nowrap" title={`${ar ? 'أساسي' : 'regular'}: ${formatNum(e.regular_pay, lang)} + ${ar ? 'إضافي' : 'overtime'}: ${formatNum(e.overtime_pay, lang)} (${formatNum(e.overtime_paid_hours, lang)}${ar ? 'س' : 'h'} × ${formatNum(e.overtime_multiplier, lang)})`}>
                      {formatNum(e.total_pay, lang)}
                      {e.overtime_paid_hours > 0 && <div className="text-[10px] font-normal text-emerald-700">+{formatNum(e.overtime_pay, lang, 2)} {ar ? 'إضافي' : 'OT'}</div>}
                      {e.allowance_amount > 0 && <div className="text-[10px] font-normal text-teal-700">{ar ? 'بدل' : 'Allowance'}: {formatNum(e.allowance_amount, lang)}</div>}
                      {e.month_sales !== undefined && <div className="text-[10px] font-normal text-slate-500">{ar ? 'مبيعات الشهر' : 'Month sales'}: {formatNum(e.month_sales, lang)}</div>}
                      {e.bonus_amount !== undefined && (
                        <div className="text-[10px] font-normal text-violet-700 flex items-center justify-end gap-1">
                          <span>{ar ? 'بونص' : 'Bonus'}</span>
                          <input
                            type="text" inputMode="decimal"
                            aria-label={`${ar ? 'بونص' : 'Bonus'} ${ar ? e.name_ar : e.name_en}`}
                            defaultValue={e.bonus_amount || ''}
                            placeholder="0"
                            title={e.bonus_note || (ar ? 'بونص اختياري في آخر الشهر' : 'Optional month-end bonus')}
                            onBlur={async (ev) => {
                              if (ev.target.value.trim() === '' && !e.bonus_amount) return;
                              const v = ev.target.value.trim() === '' ? 0 : parseMoney(ev.target.value);
                              if (v === null || v < 0) {
                                notify(ar ? 'اكتب مبلغ البونص بالأرقام.' : 'Type the bonus amount in digits.', 'error');
                                ev.target.value = String(e.bonus_amount || '');
                                return;
                              }
                              if (v === (e.bonus_amount || 0)) return;
                              try {
                                await apiRequest('/api/payroll/bonus', { method: 'PUT', body: JSON.stringify({ user_id: e.user_id, month, amount: v, note: e.bonus_note || '' }) });
                                apiRequest<any>(reportUrl).then(setReport).catch(() => {});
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
                    <td className={`px-4 py-2 text-end whitespace-nowrap ${e.advance_deduction ? 'text-rose-700 font-semibold' : 'text-slate-500'}`} title={e.advance_outstanding ? `${ar ? 'المتبقي' : 'Outstanding'}: ${formatNum(e.advance_outstanding, lang)}` : ''}>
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
