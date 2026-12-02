import React, { useState } from 'react';
import { FileText } from 'lucide-react';
import { apiDownload } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';

/** Owner only: downloads the A4 payslips PDF of the month (one page per employee). With `userId`, one button that prints just that employee's payslip. */
export const PayslipButton: React.FC<{ month: string; userId?: number }> = ({ month, userId }) => {
  const { lang, notify } = useApp();
  const ar = lang === 'ar';
  const [busy, setBusy] = useState(false);
  const download = async (fmt: 'pdf' | 'xlsx') => {
    setBusy(true);
    try {
      const one = userId ? `&user_id=${userId}` : '';
      await apiDownload(
        `/api/payroll/payslips?month=${encodeURIComponent(month)}&lang=${ar ? 'ar' : 'en'}&fmt=${fmt}${one}`,
        fmt === 'pdf' ? `payslips-${month}${userId ? `-${userId}` : ''}.pdf` : `payroll-${month}.xlsx`,
      );
    } catch (e: any) {
      notify(e.message, 'error');
    } finally {
      setBusy(false);
    }
  };
  const cls = 'px-3 py-2 min-h-10 rounded-xl border border-slate-200 bg-white text-xs font-bold flex items-center gap-2 cursor-pointer hover:bg-slate-50 disabled:opacity-50';
  if (userId) {
    return (
      <button disabled={busy} onClick={() => download('pdf')} title={ar ? 'قسيمة المرتب (PDF)' : 'Payslip (PDF)'} aria-label={ar ? 'قسيمة المرتب (PDF)' : 'Payslip (PDF)'} className={cls}>
        <FileText className="w-4 h-4 text-teal-700" />{ar ? 'قسيمة' : 'Payslip'}
      </button>
    );
  }
  return (
    <div className="flex items-center gap-2">
      <button disabled={busy} onClick={() => download('pdf')} className={cls}><FileText className="w-4 h-4 text-teal-700" />{ar ? 'قسائم المرتب (PDF)' : 'Payslips (PDF)'}</button>
      <button disabled={busy} onClick={() => download('xlsx')} className={cls}><FileText className="w-4 h-4 text-teal-700" />{ar ? 'كشف المرتبات (Excel)' : 'Payroll (Excel)'}</button>
    </div>
  );
};
