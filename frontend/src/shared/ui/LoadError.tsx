import React from 'react';
import { useApp } from '@/shared/state/AppContext';

/** Inline fetch-failure block with an Arabic-first retry button. */
export const LoadError: React.FC<{ onRetry: () => void; label?: string }> = ({ onRetry, label }) => {
  const { lang } = useApp();
  const ar = lang === 'ar';
  return (
    <div role="alert" className="bg-rose-50 rounded-2xl border border-rose-200 p-8 text-center space-y-3">
      <div className="text-rose-800 text-sm font-bold">{label ?? (ar ? 'تعذر تحميل البيانات. جرّب تاني.' : 'Could not load the data. Try again.')}</div>
      <button type="button" onClick={onRetry} className="px-4 py-2 rounded-xl bg-rose-700 hover:bg-rose-800 text-white text-xs font-bold cursor-pointer">
        {ar ? 'إعادة المحاولة' : 'Retry'}
      </button>
    </div>
  );
};
