import React, { useState } from 'react';
import { FileText } from 'lucide-react';
import { getStoredToken } from '../api';
import { useApp } from '../context/AppContext';

/** Owner only: downloads the A4 payslips PDF of the month (one page per employee). */
export const PayslipButton: React.FC<{ month: string }> = ({ month }) => {
  const { lang, notify } = useApp();
  const ar = lang === 'ar';
  const [busy, setBusy] = useState(false);
  const download = async (fmt: 'pdf' | 'xlsx') => {
    setBusy(true);
    try {
      const res = await fetch(`/api/payroll/payslips?month=${month}&lang=${ar ? 'ar' : 'en'}&fmt=${fmt}`, { headers: { Authorization: `Bearer ${getStoredToken() ?? ''}` } });
      if (!res.ok) throw new Error(ar ? 'تعذر إنشاء قسائم المرتب' : 'Could not create the payslips');
      const url = URL.createObjectURL(await res.blob());
      const a = document.createElement('a');
      a.href = url;
      a.download = fmt === 'pdf' ? `payslips-${month}.pdf` : `payroll-${month}.xlsx`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (e: any) {
      notify(e.message, 'error');
    } finally {
      setBusy(false);
    }
  };
  const cls = 'px-3 py-2 min-h-10 rounded-xl border border-slate-200 bg-white text-xs font-bold flex items-center gap-2 cursor-pointer hover:bg-slate-50 disabled:opacity-50';
  return (
    <div className="flex items-center gap-2">
      <button disabled={busy} onClick={() => download('pdf')} className={cls}><FileText className="w-4 h-4 text-teal-700" />{ar ? 'قسائم المرتب (PDF)' : 'Payslips (PDF)'}</button>
      <button disabled={busy} onClick={() => download('xlsx')} className={cls}><FileText className="w-4 h-4 text-teal-700" />{ar ? 'كشف المرتبات (Excel)' : 'Payroll (Excel)'}</button>
    </div>
  );
};
