import React, { useEffect, useState } from 'react';
import { X } from 'lucide-react';
import { apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { BranchItem } from '@/shared/types';
import { DialogBox } from '@/shared/ui/DialogBox';
import { formatNum } from '@/shared/i18n/i18n';
import { digitsToAscii } from '@/shared/lib/countInput';

interface Overview {
  sales_today: { total: number; invoices: number };
  sales_30d: { total: number; invoices: number };
  stock: {
    medicines: number;
    units: number;                 // whole boxes
    unit?: string;
    loose_units?: number;          // the opened boxes' loose tablets
    loose_unit?: string;
    tablets?: number;              // boxes x pack + loose tablets: the stock measure the rest of the app uses
    tablet_unit?: string;
    below_min: number;
    expiring_60d_units: number;
    expiring_60d_loose_units?: number;
    expiring_60d_tablets?: number;
    lowest: { medicine_id: number; name_en: string; name_ar: string; units: number; loose_units?: number; tablets?: number; min_stock: number; min_stock_tablets?: number }[];
  };
  staff: { active: number; on_now: { user_id: number; name_en: string; name_ar: string }[] };
}

/** Owner-only detail of one branch: sales, stock, staff, plus edit and stop/resume. */
export const BranchOwnerPanel: React.FC<{ branch: BranchItem; onClose: () => void; onChanged: () => void }> = ({ branch, onClose, onChanged }) => {
  const { lang, pick, money, notify } = useApp();
  const ar = lang === 'ar';
  const [data, setData] = useState<Overview | null>(null);
  const [failed, setFailed] = useState(false);
  const [form, setForm] = useState({ name_en: branch.name_en, name_ar: branch.name_ar, address: branch.address || '', phone: branch.phone || '', manager_name: branch.manager_name || '' });

  const load = () => {
    setFailed(false);
    apiRequest<Overview>(`/api/branches/${branch.id}/overview`).then(setData).catch(() => setFailed(true));
  };
  useEffect(load, [branch.id]);

  const patch = async (body: object, okMsg: string) => {
    try {
      // If-Match: the version of the branch this screen shows; the server refuses if someone else saved first
      await apiRequest(`/api/branches/${branch.id}`, {
        method: 'PATCH',
        headers: branch.etag ? { 'If-Match': branch.etag } : undefined,
        body: JSON.stringify(body),
      });
      notify(okMsg);
      onChanged();
      load();
    } catch (err: any) {
      notify(err.message, 'error');
      onChanged(); // pick up whatever the other person saved, so the next save starts from the current version
    }
  };

  const n = (v: number) => formatNum(v, ar ? 'ar' : 'en');
  const stat = (label: string, value: string, tone = 'text-slate-900') => (
    <div className="p-3 rounded-xl bg-slate-50">
      <div className="text-[11px] text-slate-400">{label}</div>
      <div className={`font-extrabold ${tone}`}>{value}</div>
    </div>
  );

  return (
    <div className="fixed inset-0 bg-slate-900/50 z-50 flex items-center justify-center p-4">
      <DialogBox onClose={onClose} labelledBy="branch-owner-title" className="bg-white rounded-3xl w-full max-w-2xl max-h-[90vh] overflow-y-auto p-6 shadow-2xl">
        <div className="flex justify-between items-center mb-4">
          <h3 id="branch-owner-title" className="font-bold">{pick(branch.name_en, branch.name_ar)} <span className="text-xs font-mono text-slate-400">{branch.code}</span></h3>
          <button type="button" aria-label={ar ? 'إغلاق' : 'Close'} onClick={onClose}><X className="w-5 h-5" /></button>
        </div>

        {failed && (
          <div role="alert" className="p-4 rounded-xl bg-red-50 text-red-700 text-xs flex items-center justify-between">
            {ar ? 'تعذر تحميل بيانات الفرع.' : 'Could not load branch data.'}
            <button type="button" onClick={load} className="font-bold underline">{ar ? 'إعادة المحاولة' : 'Retry'}</button>
          </div>
        )}
        {!data && !failed && <div className="p-8 text-center text-xs text-slate-400">{ar ? 'جاري التحميل...' : 'Loading...'}</div>}

        {data && (
          <div className="space-y-4 text-xs">
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
              {stat(ar ? 'مبيعات اليوم' : 'Sales today', money(data.sales_today.total), 'text-teal-700')}
              {stat(ar ? 'مبيعات ٣٠ يوم' : 'Sales 30 days', money(data.sales_30d.total), 'text-teal-700')}
              {stat(ar ? 'فواتير ٣٠ يوم' : 'Invoices 30 days', n(data.sales_30d.invoices))}
              {stat(ar ? 'الموظفون' : 'Staff', n(data.staff.active))}
              {stat(ar ? 'المخزون (علب)' : 'Stock (boxes)', n(data.stock.units))}
              {stat(ar ? 'المخزون (أقراص)' : 'Stock (tablets)', n(data.stock.tablets ?? 0))}
              {stat(ar ? 'أصناف' : 'Medicines', n(data.stock.medicines))}
              {stat(ar ? 'تحت الحد الأدنى' : 'Below minimum', n(data.stock.below_min), data.stock.below_min ? 'text-red-600' : 'text-slate-900')}
              {stat(ar ? 'ينتهي خلال ٦٠ يوم (علب)' : 'Expiring in 60 days (boxes)', n(data.stock.expiring_60d_units), data.stock.expiring_60d_units ? 'text-amber-600' : 'text-slate-900')}
              {stat(ar ? 'ينتهي خلال ٦٠ يوم (أقراص)' : 'Expiring in 60 days (tablets)', n(data.stock.expiring_60d_tablets ?? 0), (data.stock.expiring_60d_tablets || data.stock.expiring_60d_loose_units) ? 'text-amber-600' : 'text-slate-900')}
            </div>

            <div>
              <div className="font-bold mb-1">{ar ? 'الأقل مخزوناً' : 'Lowest stock'}</div>
              <table className="w-full">
                <tbody className="divide-y divide-slate-100">
                  {data.stock.lowest.map((m) => (
                    <tr key={m.medicine_id}>
                      <td className="py-1.5 font-semibold">{pick(m.name_en, m.name_ar)}</td>
                      <td className="py-1.5 text-end">{n(m.tablets ?? m.units)} / {n(m.min_stock_tablets ?? m.min_stock)} <span className="text-slate-400">{ar ? 'قرص' : 'tablets'}</span></td>
                      <td className="py-1.5 text-end text-slate-500">{n(m.units)} {ar ? 'علبة' : 'boxes'}{(m.loose_units || 0) > 0 ? ` + ${n(m.loose_units || 0)} ${ar ? 'قرص' : 'tablets'}` : ''}</td>
                    </tr>
                  ))}
                  {data.stock.lowest.length === 0 && <tr><td className="py-3 text-slate-400">{ar ? 'لا يوجد مخزون.' : 'No stock.'}</td></tr>}
                </tbody>
              </table>
            </div>

            <div>
              <div className="font-bold mb-1">{ar ? 'على الجهاز الآن' : 'On now'}</div>
              <div className="text-slate-600">
                {data.staff.on_now.length ? data.staff.on_now.map((s) => pick(s.name_en, s.name_ar)).join(ar ? '، ' : ', ') : (ar ? 'لا أحد' : 'Nobody')}
              </div>
            </div>
          </div>
        )}

        <form
          className="mt-5 pt-4 border-t border-slate-100 grid grid-cols-1 sm:grid-cols-2 gap-2 text-sm"
          onSubmit={(e) => { e.preventDefault(); patch(form, ar ? 'تم حفظ بيانات الفرع' : 'Branch saved'); }}
        >
          <input maxLength={120} aria-label={ar ? 'اسم الفرع (إنجليزي)' : 'Branch Name (EN)'} required value={form.name_en} onChange={(e) => setForm({ ...form, name_en: e.target.value })} className="px-3 py-2 rounded-xl border border-slate-200" />
          <input maxLength={120} aria-label={ar ? 'اسم الفرع (عربي)' : 'Branch Name (AR)'} required value={form.name_ar} onChange={(e) => setForm({ ...form, name_ar: e.target.value })} className="px-3 py-2 rounded-xl border border-slate-200" />
          <input maxLength={255} aria-label={ar ? 'العنوان' : 'Address'} value={form.address} onChange={(e) => setForm({ ...form, address: e.target.value })} className="px-3 py-2 rounded-xl border border-slate-200" />
          <input maxLength={40} inputMode="tel" dir="ltr" aria-label={ar ? 'التليفون' : 'Phone'} value={form.phone} onChange={(e) => setForm({ ...form, phone: digitsToAscii(e.target.value) })} className="px-3 py-2 rounded-xl border border-slate-200" />
          <input maxLength={120} aria-label={ar ? 'مدير الفرع' : 'Branch Manager'} value={form.manager_name} onChange={(e) => setForm({ ...form, manager_name: e.target.value })} className="px-3 py-2 rounded-xl border border-slate-200 sm:col-span-2" />
          <div className="sm:col-span-2 flex justify-between pt-1">
            {!branch.is_main ? (
              <button
                type="button"
                onClick={() => patch({ is_active: !branch.is_active }, branch.is_active ? (ar ? 'تم إيقاف الفرع' : 'Branch stopped') : (ar ? 'تم تشغيل الفرع' : 'Branch resumed'))}
                className="px-4 py-2 rounded-xl border border-slate-200 text-xs font-bold"
              >
                {branch.is_active ? (ar ? 'إيقاف الفرع' : 'Stop branch') : (ar ? 'تشغيل الفرع' : 'Resume branch')}
              </button>
            ) : <span />}
            <button type="submit" className="px-5 py-2 rounded-xl bg-teal-700 text-white text-xs font-bold">{ar ? 'حفظ' : 'Save'}</button>
          </div>
        </form>
      </DialogBox>
    </div>
  );
};
