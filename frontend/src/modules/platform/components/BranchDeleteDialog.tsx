import React, { useState } from 'react';
import { X } from 'lucide-react';
import { apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { BranchItem } from '@/shared/types';
import { DialogBox } from '@/shared/ui/DialogBox';

/** Owner-only: delete a branch with its sales, purchases, stock and shifts. The admin types the branch name to confirm. */
export const BranchDeleteDialog: React.FC<{ branch: BranchItem; onClose: () => void; onDeleted: () => void }> = ({ branch, onClose, onDeleted }) => {
  const { lang, pick, money, notify } = useApp();
  const ar = lang === 'ar';
  const [typed, setTyped] = useState('');
  const [busy, setBusy] = useState(false);
  const accepted = [branch.name_en, branch.name_ar, branch.code].map((v) => v.trim().toLowerCase());
  const matches = accepted.includes(typed.trim().toLowerCase());

  const remove = async () => {
    setBusy(true);
    try {
      await apiRequest(`/api/branches/${branch.id}?confirm=${encodeURIComponent(typed.trim())}`, { method: 'DELETE' });
      notify(ar ? 'تم مسح الفرع وبياناته' : 'Branch and its data deleted');
      onDeleted();
      onClose();
    } catch (err: any) {
      notify(err.message, 'error');
      setBusy(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4">
      <DialogBox onClose={onClose} labelledBy="branch-delete-title" className="bg-white rounded-3xl w-full max-w-md p-6 shadow-2xl">
        <div className="flex items-center justify-between mb-3">
          <h3 id="branch-delete-title" className="font-bold text-rose-700">{ar ? 'مسح الفرع' : 'Delete branch'}</h3>
          <button type="button" aria-label={ar ? 'إغلاق' : 'Close'} onClick={onClose}><X className="w-5 h-5" /></button>
        </div>
        <p className="text-sm text-slate-700">
          {ar ? 'هيتمسح فرع' : 'This will permanently delete'} <b>{pick(branch.name_en, branch.name_ar)}</b> <span className="font-mono text-xs text-slate-400">({branch.code})</span>
          {ar ? ' ومعاه مبيعاته ومشترياته ومخزونه ورديّاته. الأدوية نفسها مش هتتأثر. ومينفعش ترجّعه.' : ' with its sales, purchases, stock and shifts. The medicines themselves are not touched. This cannot be undone.'}
        </p>
        <div className="grid grid-cols-2 gap-2 mt-3 text-xs">
          <div className="p-2.5 rounded-xl bg-slate-50"><div className="text-slate-400">{ar ? 'المبيعات' : 'Sales'}</div><div className="font-extrabold">{money(branch.total_sales)}</div></div>
          <div className="p-2.5 rounded-xl bg-slate-50"><div className="text-slate-400">{ar ? 'المخزون' : 'Stock'}</div><div className="font-extrabold">{branch.active_stock_units} {ar ? 'عبوة' : 'units'}</div></div>
        </div>
        <label className="block text-xs font-semibold text-slate-500 mt-4" htmlFor="branch-delete-confirm">
          {ar ? 'اكتب اسم الفرع للتأكيد:' : 'Type the branch name to confirm:'} <span className="font-bold text-slate-800">{pick(branch.name_en, branch.name_ar)}</span>
        </label>
        <input id="branch-delete-confirm" autoComplete="off" value={typed} onChange={(e) => setTyped(e.target.value)} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200 text-sm" />
        <div className="flex justify-end gap-2 mt-4">
          <button type="button" onClick={onClose} className="px-4 py-2 rounded-xl border border-slate-200 text-xs font-bold">{ar ? 'إلغاء' : 'Cancel'}</button>
          <button type="button" disabled={!matches || busy} onClick={remove} className="px-5 py-2 rounded-xl bg-rose-700 hover:bg-rose-800 disabled:opacity-40 disabled:cursor-not-allowed text-white text-xs font-bold cursor-pointer">
            {ar ? 'مسح نهائي' : 'Delete permanently'}
          </button>
        </div>
      </DialogBox>
    </div>
  );
};
