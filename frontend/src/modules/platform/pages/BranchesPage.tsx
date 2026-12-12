import React, { useEffect, useState } from 'react';
import { Building2, ArrowLeftRight, Plus, X } from 'lucide-react';
import { apiRequest, fetchAllMedicines } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { useSubmitGuard } from '@/shared/hooks/useSubmitGuard';
import { formatDate, formatNum } from '@/shared/i18n/i18n';
import { countErrorText, parseCount } from '@/shared/lib/countInput';
import { BranchItem, MedicineItem } from '@/shared/types';
import { Skeleton } from '@/shared/ui/Skeleton';
import { DialogBox } from '@/shared/ui/DialogBox';
import { BranchOwnerPanel } from '@/modules/platform/components/BranchOwnerPanel';
import { BranchDeleteDialog } from '@/modules/platform/components/BranchDeleteDialog';
import { digitsToAscii } from '@/shared/lib/countInput';
import { isOwnerRole } from '@/shared/lib/roles';

const EMPTY_BRANCH_FORM = { name_en: '', name_ar: '', code: '', address: '', phone: '', manager_name: '' };
const EMPTY_TRANSFER_FORM = { from_branch_id: 0, to_branch_id: 0, medicine_id: '', quantity: '5', notes: '' };

export const BranchesPage: React.FC = () => {
  const { user, lang, pick, money, branches, refreshGlobal, notify } = useApp();
  const guard = useSubmitGuard();
  const [transfers, setTransfers] = useState<any[]>([]);
  const [medicines, setMedicines] = useState<MedicineItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState(false);
  const [branchModal, setBranchModal] = useState(false);
  const [detail, setDetail] = useState<BranchItem | null>(null);
  const [deleting, setDeleting] = useState<BranchItem | null>(null);
  const [branchForm, setBranchForm] = useState(EMPTY_BRANCH_FORM);
  // 0 means "not chosen yet": the branches may still be loading, so the defaults are worked out from the live list below.
  const [trForm, setTrForm] = useState(EMPTY_TRANSFER_FORM);

  const activeBranches = branches.filter((b) => b.is_active !== false);
  const isActive = (id: number) => activeBranches.some((b) => b.id === id);
  const fromBranchId = isActive(trForm.from_branch_id) ? trForm.from_branch_id : activeBranches[0]?.id ?? 0;
  const toBranchId = isActive(trForm.to_branch_id) ? trForm.to_branch_id : activeBranches.find((b) => b.id !== fromBranchId)?.id ?? 0;
  const sameBranch = fromBranchId === toBranchId;

  const load = async () => {
    try {
      const [tr, meds] = await Promise.all([
        apiRequest<any[]>('/api/branches/transfers'),
        fetchAllMedicines<MedicineItem>(),
      ]);
      setTransfers(tr);
      setMedicines(meds);
      setLoadError(false);
    } catch {
      setLoadError(true);
      notify(lang === 'ar' ? 'تعذر تحميل بيانات الفروع. جرّب تاني.' : 'Could not load branch data. Try again.', 'error');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load();
  }, []);

  const handleAddBranch = (e: React.FormEvent) => {
    e.preventDefault();
    return guard(async () => {
      try {
        await apiRequest('/api/branches', { method: 'POST', body: JSON.stringify(branchForm) });
        notify(lang === 'ar' ? 'تم إنشاء الفرع' : 'Branch created');
        setBranchModal(false);
        setBranchForm(EMPTY_BRANCH_FORM);
        await refreshGlobal();
      } catch (err: any) {
        notify(err.message, 'error');
      }
    });
  };

  const handleTransfer = (e: React.FormEvent) => {
    e.preventDefault();
    // the quantity field is plain text so an Arabic keyboard works (٥); parse what was typed here
    const qty = parseCount(trForm.quantity);
    if ('error' in qty) { notify(countErrorText(qty.error, pick), 'error'); return; }
    const qtyValue = 'value' in qty ? qty.value : 0;
    if (qtyValue < 1) { notify(pick('The quantity must be at least 1.', 'الكمية لازم تكون 1 على الأقل.'), 'error'); return; }
    return guard(async () => {
      try {
        const res = await apiRequest<{ transfer_number: string }>('/api/branches/transfers', {
          method: 'POST',
          body: JSON.stringify({
            from_branch_id: fromBranchId,
            to_branch_id: toBranchId,
            medicine_id: Number(trForm.medicine_id),
            quantity: qtyValue,
            notes: trForm.notes,
          }),
        });
        notify(lang === 'ar' ? `تم تنفيذ التحويل: ${res.transfer_number}` : `Stock transfer completed: ${res.transfer_number}`);
        setTrForm({ ...EMPTY_TRANSFER_FORM, from_branch_id: fromBranchId, to_branch_id: toBranchId });
        await Promise.all([load(), refreshGlobal()]);
      } catch (err: any) {
        notify(err.message, 'error');
      }
    });
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 className="font-bold text-slate-900">{lang === 'ar' ? 'فروع الصيدلية والمقارنة' : 'Pharmacy Branches & Performance'}</h3>
          <p className="text-xs text-slate-500">{lang === 'ar' ? 'قاعدة بيانات مركزية مع مخزون FEFO مستقل لكل فرع' : 'Centralized database with isolated per-branch FEFO inventories'}</p>
        </div>
        {isOwnerRole(user?.role) && (
          <button
            onClick={() => setBranchModal(true)}
            className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-teal-700 text-white text-xs font-bold cursor-pointer whitespace-nowrap shrink-0"
          >
            <Plus className="w-4 h-4" />
            {lang === 'ar' ? 'إضافة فرع' : 'Add Branch'}
          </button>
        )}
      </div>

      {/* Branch Cards */}
      <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
        {branches.map((b) => (
          <div key={b.id} className="bg-white rounded-2xl border border-slate-200 p-5 space-y-3">
            <div className="flex items-start justify-between">
              <div className="flex items-center gap-2.5">
                <div className="w-9 h-9 rounded-xl bg-teal-50 text-teal-700 flex items-center justify-center">
                  <Building2 className="w-5 h-5" />
                </div>
                <div>
                  <div className="font-bold text-slate-900">{pick(b.name_en, b.name_ar)}</div>
                  <div className="text-[11px] font-mono text-slate-400">{b.code}</div>
                </div>
              </div>
              {b.is_main && <span className="px-2 py-0.5 rounded-full bg-teal-100 text-teal-800 text-[10px] font-bold">{lang === 'ar' ? 'الرئيسي' : 'HQ'}</span>}
            </div>
            <div className="text-xs text-slate-500">{b.address} • {b.phone}</div>
            {isOwnerRole(user?.role) && (
              <div className="flex flex-wrap items-center gap-2">
                <button type="button" onClick={() => setDetail(b)} className="px-3 py-1.5 rounded-xl border border-slate-200 text-xs font-bold text-teal-700 hover:bg-teal-50 min-h-10 inline-flex items-center">
                  {lang === 'ar' ? 'تعديل' : 'Edit'}
                </button>
                {!b.is_main && (
                  <button type="button" onClick={() => setDeleting(b)} className="px-3 py-1.5 rounded-xl border border-rose-200 text-xs font-bold text-rose-700 hover:bg-rose-50 min-h-10 inline-flex items-center">
                    {lang === 'ar' ? 'مسح' : 'Delete'}
                  </button>
                )}
                <button type="button" onClick={() => setDetail(b)} className="text-xs font-bold text-teal-700 hover:underline min-h-10 inline-flex items-center">
                  {lang === 'ar' ? 'تفاصيل وإدارة الفرع' : 'Branch details & settings'}
                </button>
              </div>
            )}
            <div className="grid grid-cols-2 gap-2 pt-3 border-t border-slate-100 text-xs">
              <div className="p-2.5 rounded-xl bg-slate-50">
                <div className="text-slate-400">{lang === 'ar' ? 'المبيعات' : 'Sales'}</div>
                <div className="font-extrabold text-teal-700">{money(b.total_sales)}</div>
              </div>
              <div className="p-2.5 rounded-xl bg-slate-50">
                <div className="text-slate-400">{lang === 'ar' ? 'المخزون المتاح' : 'Active Stock'}</div>
                <div className="font-extrabold text-slate-900">{formatNum(b.active_stock_units, lang)} {lang === 'ar' ? 'عبوة' : 'units'}</div>
              </div>
            </div>
          </div>
        ))}
      </div>

      {/* Stock Transfer + Ledger */}
      <div className="grid grid-cols-1 xl:grid-cols-3 gap-6">
        <div className="bg-white rounded-2xl border border-slate-200 p-5">
          <h3 className="font-bold text-slate-900 mb-3 flex items-center gap-2">
            <ArrowLeftRight className="w-4 h-4 text-teal-700" />
            {lang === 'ar' ? 'تحويل مخزون بين الفروع' : 'Inter-Branch Stock Transfer'}
          </h3>
          <form onSubmit={handleTransfer} className="space-y-3 text-sm">
            <div>
              <label className="text-xs font-semibold text-slate-500">{lang === 'ar' ? 'من فرع' : 'From Branch'}</label>
              <select aria-label={lang === 'ar' ? 'من فرع' : 'From Branch'} value={fromBranchId} onChange={(e) => setTrForm({ ...trForm, from_branch_id: Number(e.target.value) })} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200 bg-white">
                {activeBranches.map((b) => <option key={b.id} value={b.id}>{pick(b.name_en, b.name_ar)}</option>)}
              </select>
            </div>
            <div>
              <label className="text-xs font-semibold text-slate-500">{lang === 'ar' ? 'إلى فرع' : 'To Branch'}</label>
              <select aria-label={lang === 'ar' ? 'إلى فرع' : 'To Branch'} value={toBranchId} onChange={(e) => setTrForm({ ...trForm, to_branch_id: Number(e.target.value) })} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200 bg-white">
                {activeBranches.map((b) => <option key={b.id} value={b.id}>{pick(b.name_en, b.name_ar)}</option>)}
              </select>
            </div>
            <div>
              <label className="text-xs font-semibold text-slate-500">{lang === 'ar' ? 'الدواء' : 'Medicine'}</label>
              <select required aria-label={lang === 'ar' ? 'الدواء' : 'Medicine'} value={trForm.medicine_id} onChange={(e) => setTrForm({ ...trForm, medicine_id: e.target.value })} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200 bg-white">
                <option value="">{lang === 'ar' ? '-- اختر الدواء --' : '-- Select Medicine --'}</option>
                {medicines.map((m) => <option key={m.id} value={m.id}>{pick(m.name_en, m.name_ar)}</option>)}
              </select>
            </div>
            <input type="text" inputMode="numeric" dir="ltr" required value={trForm.quantity} onChange={(e) => setTrForm({ ...trForm, quantity: e.target.value })} placeholder={lang === 'ar' ? 'الكمية' : 'Quantity'} aria-label={lang === 'ar' ? 'الكمية' : 'Quantity'} className="w-full px-3 py-2 rounded-xl border border-slate-200" />
            <input aria-label={lang === 'ar' ? 'ملاحظات التحويل' : 'Transfer notes'} value={trForm.notes} onChange={(e) => setTrForm({ ...trForm, notes: e.target.value })} placeholder={lang === 'ar' ? 'ملاحظات التحويل' : 'Transfer notes'} className="w-full px-3 py-2 rounded-xl border border-slate-200" />
            {sameBranch && <p role="alert" className="text-xs text-rose-700">{lang === 'ar' ? 'اختار فرعين مختلفين للتحويل.' : 'Pick two different branches.'}</p>}
            <button type="submit" disabled={sameBranch} className="w-full py-2.5 rounded-xl bg-teal-700 hover:bg-teal-800 disabled:opacity-50 disabled:cursor-not-allowed text-white text-xs font-bold cursor-pointer">
              {lang === 'ar' ? 'تنفيذ التحويل (FEFO)' : 'Execute FEFO Transfer'}
            </button>
          </form>
        </div>

        <div className="xl:col-span-2 bg-white rounded-2xl border border-slate-200 overflow-x-auto">
          <div className="p-4 border-b border-slate-100 font-bold text-sm">{lang === 'ar' ? 'سجل التحويلات بين الفروع' : 'Recent Stock Transfers'}</div>
          <table className="w-full text-xs">
            <thead className="bg-slate-50 text-slate-500 uppercase">
              <tr>
                <th className="px-4 py-2.5 text-start">{lang === 'ar' ? 'المرجع' : 'Ref #'}</th>
                <th className="px-4 py-2.5 text-start">{lang === 'ar' ? 'الدواء' : 'Medicine'}</th>
                <th className="px-4 py-2.5 text-start">{lang === 'ar' ? 'المسار' : 'Route'}</th>
                <th className="px-4 py-2.5 text-center">{lang === 'ar' ? 'الكمية' : 'Qty'}</th>
                <th className="px-4 py-2.5 text-end">{lang === 'ar' ? 'التاريخ' : 'Date'}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {transfers.map((tr) => (
                <tr key={tr.id}>
                  <td className="px-4 py-2.5 font-mono font-bold text-teal-700">{tr.transfer_number}</td>
                  <td className="px-4 py-2.5 font-semibold">{pick(tr.medicine_name_en, tr.medicine_name_ar)}</td>
                  <td className="px-4 py-2.5">{pick(tr.from_branch_en, tr.from_branch_ar)} {lang === 'ar' ? '←' : '→'} {pick(tr.to_branch_en, tr.to_branch_ar)}</td>
                  <td className="px-4 py-2.5 text-center font-bold">{formatNum(tr.quantity, lang)}</td>
                  <td className="px-4 py-2.5 text-end text-slate-400">{formatDate(tr.created_at, lang)}</td>
                </tr>
              ))}
              {loading && [0, 1, 2].map((i) => (
                <tr key={`sk${i}`} role="status" aria-label={lang === 'ar' ? 'جاري تحميل التحويلات' : 'Loading transfers'}>
                  <td colSpan={5} className="px-4 py-3"><Skeleton className="h-4 w-full" /></td>
                </tr>
              ))}
              {!loading && loadError && transfers.length === 0 && (
                <tr role="alert"><td colSpan={5} className="px-4 py-8 text-center text-rose-700">
                  <div className="font-bold mb-2">{lang === 'ar' ? 'مقدرناش نحمّل سجل التحويلات' : 'We could not load the transfers'}</div>
                  <button onClick={() => { setLoading(true); load(); }} className="px-3.5 py-1.5 rounded-xl bg-white border border-rose-200 text-xs font-bold cursor-pointer">{lang === 'ar' ? 'إعادة المحاولة' : 'Retry'}</button>
                </td></tr>
              )}
              {!loading && !loadError && transfers.length === 0 && (
                <tr><td colSpan={5} className="px-4 py-8 text-center text-slate-400">{lang === 'ar' ? 'لا توجد تحويلات بين الفروع حتى الآن.' : 'No inter-branch transfers recorded yet.'}</td></tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      {deleting && <BranchDeleteDialog branch={deleting} onClose={() => setDeleting(null)} onDeleted={() => { load(); refreshGlobal(); }} />}
      {detail && <BranchOwnerPanel branch={branches.find((x) => x.id === detail.id) || detail} onClose={() => setDetail(null)} onChanged={refreshGlobal} />}

      {/* Add Branch Modal */}
      {branchModal && (
        <div className="fixed inset-0 bg-slate-900/50 z-50 flex items-center justify-center p-4">
          <DialogBox onClose={() => setBranchModal(false)} labelledBy="branch-title" className="bg-white rounded-3xl w-full max-w-md p-6 shadow-2xl">
            <div className="flex justify-between items-center mb-4">
              <h3 id="branch-title" className="font-bold">{lang === 'ar' ? 'إضافة فرع جديد للصيدلية' : 'Add New Pharmacy Branch'}</h3>
              <button type="button" aria-label={lang === 'ar' ? 'إغلاق' : 'Close'} onClick={() => setBranchModal(false)}><X className="w-5 h-5" /></button>
            </div>
            <form onSubmit={handleAddBranch} className="space-y-3 text-sm">
              <input aria-label={lang === 'ar' ? 'اسم الفرع (إنجليزي)' : 'Branch Name (EN)'} maxLength={120} required placeholder={lang === 'ar' ? 'اسم الفرع (إنجليزي)' : 'Branch Name (EN)'} value={branchForm.name_en} onChange={(e) => setBranchForm({ ...branchForm, name_en: e.target.value })} className="w-full px-3 py-2 rounded-xl border border-slate-200" />
              <input aria-label={lang === 'ar' ? 'اسم الفرع (عربي)' : 'Branch Name (AR)'} maxLength={120} required placeholder={lang === 'ar' ? 'اسم الفرع (عربي)' : 'Branch Name (AR)'} value={branchForm.name_ar} onChange={(e) => setBranchForm({ ...branchForm, name_ar: e.target.value })} className="w-full px-3 py-2 rounded-xl border border-slate-200" />
              <input aria-label={lang === 'ar' ? 'الكود (مثال: BR-ALEX-04)' : 'Code (e.g. BR-ALEX-04)'} maxLength={30} required placeholder={lang === 'ar' ? 'الكود (مثال: BR-ALEX-04)' : 'Code (e.g. BR-ALEX-04)'} value={branchForm.code} onChange={(e) => setBranchForm({ ...branchForm, code: e.target.value })} className="w-full px-3 py-2 rounded-xl border border-slate-200 font-mono" />
              <input aria-label={lang === 'ar' ? 'العنوان' : 'Address'} maxLength={255} placeholder={lang === 'ar' ? 'العنوان' : 'Address'} value={branchForm.address} onChange={(e) => setBranchForm({ ...branchForm, address: e.target.value })} className="w-full px-3 py-2 rounded-xl border border-slate-200" />
              <input aria-label={lang === 'ar' ? 'التليفون' : 'Phone'} maxLength={40} inputMode="tel" dir="ltr" placeholder={lang === 'ar' ? 'التليفون' : 'Phone'} value={branchForm.phone} onChange={(e) => setBranchForm({ ...branchForm, phone: digitsToAscii(e.target.value) })} className="w-full px-3 py-2 rounded-xl border border-slate-200" />
              <input aria-label={lang === 'ar' ? 'مدير الفرع' : 'Branch Manager'} maxLength={120} placeholder={lang === 'ar' ? 'مدير الفرع' : 'Branch Manager'} value={branchForm.manager_name} onChange={(e) => setBranchForm({ ...branchForm, manager_name: e.target.value })} className="w-full px-3 py-2 rounded-xl border border-slate-200" />
              <div className="flex justify-end gap-2 pt-2">
                <button type="button" onClick={() => setBranchModal(false)} className="px-4 py-2 rounded-xl border border-slate-200 text-xs font-bold">{lang === 'ar' ? 'إلغاء' : 'Cancel'}</button>
                <button type="submit" className="px-5 py-2 rounded-xl bg-teal-700 text-white text-xs font-bold">{lang === 'ar' ? 'حفظ الفرع' : 'Save Branch'}</button>
              </div>
            </form>
          </DialogBox>
        </div>
      )}
    </div>
  );
};
