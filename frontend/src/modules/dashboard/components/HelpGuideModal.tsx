import React from 'react';
import { X } from 'lucide-react';
import { useApp } from '@/shared/state/AppContext';
import { useDialogA11y } from '@/shared/hooks/useDialogA11y';
import { PageId } from '@/shared/types';

interface GuideStep { ar: string; en: string; bodyAr: string; bodyEn: string; page: PageId }

/** Short owner quick-start. The longer version with screenshots is docs/owner-quick-start.md. */
export const GUIDE_STEPS: GuideStep[] = [
  { page: 'security', ar: 'أمّن الحساب', en: 'Secure the account', bodyAr: 'غيّر كلمة سر المالك من أيقونة المفتاح تحت، واعمل نسخة احتياطية من شاشة الأمان.', bodyEn: 'Change the owner password with the key icon below, and take a backup from the Security page.' },
  { page: 'employees', ar: 'ضيف الموظفين', en: 'Add your staff', bodyAr: 'من «الموظفين» ضيف كل واحد بدوره (كاشير، صيدلي...) وحدد المرتب. صلاحياته بتتحدد من الدور.', bodyEn: 'On Employees add each person with a role and salary. Permissions follow the role.' },
  { page: 'shifts', ar: 'افتح الشيفت', en: 'Open a shift', bodyAr: 'من «الشيفتات» افتح الشيفت وادخل العهدة (الكاش في الدرج) قبل أول بيعة.', bodyEn: 'On Shifts open the shift and enter the opening cash before the first sale.' },
  { page: 'pos', ar: 'بيع من الكاشير', en: 'Sell at the POS', bodyAr: 'من «نقطة البيع» اختار الأصناف وأتمم البيع. كل بيعة بتتسجل على الموظف والشيفت.', bodyEn: 'Use the POS to pick items and complete the sale. Each sale is recorded against the employee and shift.' },
  { page: 'shifts', ar: 'اقفل الشيفت', en: 'Close the shift', bodyAr: 'آخر اليوم عدّ الكاش واقفل الشيفت. لو فيه فرق لازم تكتب سببه.', bodyEn: 'At day end count the cash and close the shift. Any difference needs a reason.' },
  { page: 'dashboard', ar: 'راجع الأرقام', en: 'Review the numbers', bodyAr: 'من «لوحة التحكم» و«التقارير» و«المالية» تتابع المبيعات والمصروفات والربح (للمالك بس).', bodyEn: 'Dashboard, Reports and Finance show sales, expenses and profit (owner only).' },
];

export const HelpGuideModal: React.FC<{ onClose: () => void }> = ({ onClose }) => {
  const { lang, setPage } = useApp();
  const ar = lang === 'ar';
  const ref = useDialogA11y<HTMLDivElement>(onClose);
  return (
    <div className="fixed inset-0 bg-slate-900/50 z-50 flex items-center justify-center p-4">
      <div ref={ref} role="dialog" aria-modal="true" aria-labelledby="help-title" data-testid="help-guide" className="bg-white rounded-3xl w-full max-w-lg p-6 shadow-2xl space-y-3 max-h-[90vh] overflow-y-auto">
        <div className="flex justify-between items-center">
          <h3 id="help-title" className="font-bold">{ar ? 'دليل البدء السريع للمالك' : 'Owner quick-start guide'}</h3>
          <button type="button" onClick={onClose} aria-label={ar ? 'إغلاق' : 'Close'}><X className="w-5 h-5" /></button>
        </div>
        <ol className="space-y-3">
          {GUIDE_STEPS.map((s, i) => (
            <li key={i} className="flex gap-3">
              <span className="w-6 h-6 shrink-0 rounded-full bg-teal-700 text-white text-xs font-bold flex items-center justify-center">{i + 1}</span>
              <div className="min-w-0">
                <button type="button" onClick={() => { setPage(s.page); onClose(); }} className="font-bold text-sm text-teal-800 hover:underline cursor-pointer">{ar ? s.ar : s.en}</button>
                <p className="text-xs text-slate-600 mt-0.5">{ar ? s.bodyAr : s.bodyEn}</p>
              </div>
            </li>
          ))}
        </ol>
        <p className="text-[11px] text-slate-500">{ar ? 'الشرح الكامل بالصور: docs/owner-quick-start.md' : 'Full guide with screenshots: docs/owner-quick-start.md'}</p>
      </div>
    </div>
  );
};
