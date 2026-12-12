import React, { useEffect, useState } from 'react';
import { CalendarDays, AlertTriangle, Trash2 } from 'lucide-react';
import { apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { formatHM } from '@/shared/i18n/dateFormat';
import { formatNum } from '@/shared/i18n/i18n';
import { useAbortSignal, useMountSignal } from '@/shared/hooks/useAbortSignal';
import { DAY_AR, DAY_EN, RotaSlot, WEEK_ORDER } from '@/modules/hr/components/MyRota';
import { isRefusal } from '@/shared/api/refusal';

export const RotaPage: React.FC = () => {
  const { lang, notify } = useApp();
  const nextSignal = useAbortSignal();
  const getMountSignal = useMountSignal();
  const ar = lang === 'ar';
  const [users, setUsers] = useState<any[]>([]);
  const [slots, setSlots] = useState<RotaSlot[]>([]);
  const [form, setForm] = useState({ user_id: '', weekday: '5', start_time: '09:00', end_time: '17:00', note: '' });
  const [busy, setBusy] = useState(false);

  const load = async () => {
    const signal = nextSignal();
    try {
      const r = await apiRequest<{ entries: RotaSlot[] }>('/api/rota', { signal });
      setSlots(Array.isArray(r?.entries) ? r.entries : []);
    } catch (e: any) {
      if (e?.name === 'AbortError') return;
      notify(e.message, 'error');
    }
  };
  useEffect(() => {
    load();
    apiRequest<any[]>('/api/users', { signal: getMountSignal() }).then((u) => setUsers(u.filter((x) => x.is_active !== false))).catch((e) => { if (e?.name !== 'AbortError') setUsers([]); });
  }, []);

  const add = async () => {
    setBusy(true);
    try {
      const r = await apiRequest<RotaSlot>('/api/rota', { method: 'POST', body: JSON.stringify({ user_id: Number(form.user_id), weekday: Number(form.weekday), start_time: form.start_time, end_time: form.end_time, note: form.note }) });
      const w = r?.warnings?.[0];
      notify(w ? (ar ? `تمت الإضافة. تنبيه: ${w.message_ar}` : `Added. Warning: ${w.message_en}`) : (ar ? 'تمت إضافة الموعد' : 'Slot added'), w ? 'info' : 'success');
      await load();
    } catch (e: any) {
      notify((isRefusal(e, 'rota_slot_overlap') || /overlap/i.test(e.message)) ? (ar ? 'الموعد بيتعارض مع موعد تاني لنفس الموظف' : e.message) : e.message, 'error');
    } finally {
      setBusy(false);
    }
  };
  const remove = async (s: RotaSlot) => {
    if (!window.confirm(ar ? 'مسح الموعد ده؟' : 'Delete this slot?')) return;
    try {
      await apiRequest(`/api/rota/${s.id}`, { method: 'DELETE' });
      notify(ar ? 'تم مسح الموعد' : 'Slot deleted', 'success');
      await load();
    } catch (e: any) {
      notify(e.message, 'error');
    }
  };

  const call = async (path: string, body: object, ok: string) => {
    try {
      const r: any = await apiRequest(path, { method: 'POST', body: JSON.stringify(body) });
      notify(typeof r?.removed === 'number' && r.removed > 0 ? `${ok} (${formatNum(r.removed, lang)})` : ok, 'success');
      await load();
    } catch (e: any) {
      notify((isRefusal(e, 'rota_copy_overlap') || /overlap/i.test(e.message)) ? (ar ? 'النسخ هيتعارض مع مواعيد موجودة. استخدم الاستبدال.' : e.message) : e.message, 'error');
    }
  };
  const copyTo = (from: number, to: number) => {
    if (!to) return;
    const replace = window.confirm(ar ? 'استبدال مواعيد الموظف التاني الحالية؟ (إلغاء = إضافة فقط)' : 'Replace the other employee\'s current slots? (Cancel = add only)');
    return call('/api/rota/copy', { from_user_id: from, to_user_id: to, replace }, ar ? 'تم نسخ الجدول' : 'Schedule copied');
  };

  const employees = Array.from(new Map(slots.map((s) => [s.user_id, s])).values());
  const warned = slots.filter((s) => s.warnings.length > 0);
  const nm = (s: RotaSlot) => (ar ? s.name_ar : s.name_en);
  const valid = Number(form.user_id) > 0 && form.start_time !== form.end_time;
  const inp = 'block mt-1 w-full px-3 py-2 rounded-xl border border-slate-200 text-sm';

  return (
    <div className="space-y-5 max-w-6xl">
      <div>
        <h3 className="font-bold text-slate-900 flex items-center gap-2"><CalendarDays className="w-5 h-5 text-teal-700" />{ar ? 'جدول المناوبات الأسبوعي' : 'Weekly shift rota'}</h3>
        <p className="text-xs text-slate-500">{ar ? 'مواعيد ثابتة كل أسبوع لكل موظف. كل موظف بيشوف مواعيده في صفحة ساعات عملي.' : 'Fixed weekly slots per employee. Each employee sees their own on My Hours.'}</p>
      </div>

      <div className="bg-white border border-slate-200 rounded-2xl p-4 grid gap-3 grid-cols-1 sm:grid-cols-2 xl:grid-cols-6 items-end">
        <label className="text-xs text-slate-500 sm:col-span-2 xl:col-span-2">{ar ? 'الموظف' : 'Employee'}
          <select aria-label={ar ? 'الموظف' : 'Employee'} value={form.user_id} onChange={(e) => setForm({ ...form, user_id: e.target.value })} className={inp}>
            <option value="">{ar ? 'اختار موظف' : 'Choose'}</option>
            {users.map((u) => <option key={u.id} value={u.id}>{ar ? u.full_name_ar : u.full_name_en}</option>)}
          </select>
        </label>
        <label className="text-xs text-slate-500">{ar ? 'اليوم' : 'Day'}
          <select aria-label={ar ? 'اليوم' : 'Day'} value={form.weekday} onChange={(e) => setForm({ ...form, weekday: e.target.value })} className={inp}>
            {WEEK_ORDER.map((d) => <option key={d} value={d}>{ar ? DAY_AR[d] : DAY_EN[d]}</option>)}
          </select>
        </label>
        <label className="text-xs text-slate-500">{ar ? 'من' : 'From'}
          <input aria-label={ar ? 'من' : 'From'} type="time" value={form.start_time} onChange={(e) => setForm({ ...form, start_time: e.target.value })} className={inp} />
        </label>
        <label className="text-xs text-slate-500">{ar ? 'إلى' : 'To'}
          <input aria-label={ar ? 'إلى' : 'To'} type="time" value={form.end_time} onChange={(e) => setForm({ ...form, end_time: e.target.value })} className={inp} />
        </label>
        <button disabled={busy || !valid} onClick={add} className="px-4 py-2.5 min-h-10 rounded-xl bg-teal-700 hover:bg-teal-800 disabled:opacity-50 text-white text-xs font-bold cursor-pointer whitespace-nowrap">{ar ? 'إضافة موعد' : 'Add slot'}</button>
        <div className="sm:col-span-2 xl:col-span-6 text-[11px] text-slate-400">{ar ? 'لو وقت النهاية أقل من البداية يبقى الموعد بيعدي منتصف الليل.' : 'An end time earlier than the start means the shift runs past midnight.'}</div>
      </div>

      {warned.length > 0 && (
        <div className="bg-amber-50 border border-amber-200 rounded-2xl p-4 text-xs space-y-1" data-testid="rota-warnings">
          <div className="font-bold text-amber-800 flex items-center gap-2"><AlertTriangle className="w-4 h-4" />{ar ? 'تنبيهات' : 'Warnings'}</div>
          {warned.map((s) => s.warnings.map((w) => (
            <div key={`${s.id}-${w.code}`}>{nm(s)} - {ar ? DAY_AR[s.weekday] : DAY_EN[s.weekday]}: {ar ? w.message_ar : w.message_en}</div>
          )))}
        </div>
      )}

      <div className="bg-white border border-slate-200 rounded-2xl p-4 overflow-x-auto">
        {employees.length === 0 ? <div className="text-xs text-slate-500">{ar ? 'لا توجد مواعيد بعد' : 'No slots yet'}</div> : (
          <table className="w-full text-xs min-w-[640px]" data-testid="rota-grid">
            <thead><tr className="text-slate-500">
              <th className="text-start py-2">{ar ? 'الموظف' : 'Employee'}</th>
              {WEEK_ORDER.map((d) => <th key={d} className="text-start">{ar ? DAY_AR[d] : DAY_EN[d]}</th>)}
            </tr></thead>
            <tbody>
              {employees.map((e) => (
                <tr key={e.user_id} className="border-t border-slate-100 align-top">
                  <td className="py-2 pe-2">
                    <div className="font-bold">{nm(e)}</div>
                    <select aria-label={ar ? `نسخ جدول ${nm(e)} إلى` : `Copy ${nm(e)} to`} value="" onChange={(ev) => copyTo(e.user_id, Number(ev.target.value))} className="mt-1 w-full px-1 py-1 rounded-lg border border-slate-200 text-[11px]">
                      <option value="">{ar ? 'نسخ الجدول إلى...' : 'Copy to...'}</option>
                      {users.filter((u) => u.id !== e.user_id).map((u) => <option key={u.id} value={u.id}>{ar ? u.full_name_ar : u.full_name_en}</option>)}
                    </select>
                    <div className="mt-1 flex flex-col gap-0.5 text-[11px]">
                      <button onClick={() => call('/api/rota/sync-weekly-off', { user_id: e.user_id, direction: 'rota_to_off' }, ar ? 'الإجازة الأسبوعية اتحدثت من الجدول' : 'Weekly off set from the rota')} className="text-teal-700 underline text-start cursor-pointer">{ar ? 'الإجازة = الأيام الفاضية' : 'Day off = free days'}</button>
                      <button onClick={() => call('/api/rota/sync-weekly-off', { user_id: e.user_id, direction: 'off_to_rota' }, ar ? 'اتمسحت المواعيد في يوم الإجازة' : 'Slots on the day off removed')} className="text-amber-700 underline text-start cursor-pointer">{ar ? 'مسح مواعيد يوم الإجازة' : 'Clear slots on day off'}</button>
                    </div>
                  </td>
                  {WEEK_ORDER.map((d) => (
                    <td key={d} className="py-2 pe-1">
                      {slots.filter((s) => s.user_id === e.user_id && s.weekday === d).map((s) => (
                        <div key={s.id} data-testid="rota-slot" title={s.warnings.map((w) => (ar ? w.message_ar : w.message_en)).join(' / ')}
                          className={`flex items-center gap-1 rounded-lg px-2 py-1 mb-1 ${s.warnings.length ? 'bg-amber-100 text-amber-900' : 'bg-teal-50 text-teal-900'}`}>
                          <span dir="ltr">{formatHM(s.start_time, lang)}-{formatHM(s.end_time, lang)}{s.overnight ? ' ☾' : ''}</span>
                          {s.warnings.length > 0 && <AlertTriangle className="w-3 h-3" />}
                          <button aria-label={ar ? 'مسح' : 'Delete'} onClick={() => remove(s)} className="ms-auto cursor-pointer"><Trash2 className="w-3 h-3" /></button>
                        </div>
                      ))}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
};
