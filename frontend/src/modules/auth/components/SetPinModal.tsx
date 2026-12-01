import React, { useState } from 'react';
import { X } from 'lucide-react';
import { apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { useDialogA11y } from '@/shared/hooks/useDialogA11y';
import { digitsToAscii } from '@/shared/lib/countInput';

export const SetPinModal: React.FC<{ onClose: () => void; intro?: string }> = ({ onClose, intro }) => {
  const { lang, notify } = useApp();
  const ar = lang === 'ar';
  const [password, setPassword] = useState('');
  const [pin, setPin] = useState('');
  const [busy, setBusy] = useState(false);
  const formRef = useDialogA11y<HTMLFormElement>(onClose);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    try {
      await apiRequest('/api/auth/pin', { method: 'PUT', body: JSON.stringify({ current_password: password, pin }) });
      notify(ar ? 'تم حفظ الرقم السري' : 'PIN saved');
      onClose();
    } catch (err: any) {
      notify(err.message, 'error');
    } finally {
      setBusy(false);
    }
  };

  const input = 'w-full px-3 py-2 rounded-xl border border-slate-200 text-sm';
  return (
    <div className="fixed inset-0 bg-slate-900/50 z-50 flex items-center justify-center p-4">
      <form ref={formRef} role="dialog" aria-modal="true" aria-labelledby="pin-title" onSubmit={submit} className="bg-white rounded-3xl w-full max-w-sm p-6 shadow-2xl space-y-3">
        <div className="flex justify-between items-center">
          <h3 id="pin-title" className="font-bold">{ar ? 'رقمي السري للتبديل السريع' : 'My quick-switch PIN'}</h3>
          <button type="button" onClick={onClose} aria-label={ar ? 'إغلاق' : 'Close'}><X className="w-5 h-5" /></button>
        </div>
        {intro && <p className="text-xs text-slate-600">{intro}</p>}
        <input required type="password" autoComplete="current-password" aria-label={ar ? 'كلمة المرور الحالية' : 'Current password'} placeholder={ar ? 'كلمة المرور الحالية' : 'Current password'} value={password} onChange={(e) => setPassword(e.target.value)} className={input} />
        <input required inputMode="numeric" pattern="\d{4,8}" autoComplete="off" aria-label={ar ? 'الرقم السري' : 'PIN'} placeholder={ar ? 'رقم سري من 4 إلى 8 أرقام' : 'PIN, 4 to 8 digits'} value={pin} onChange={(e) => setPin(digitsToAscii(e.target.value).replace(/\D/g, '').slice(0, 8))} className={input} />
        <div className="flex justify-end gap-2 pt-1">
          <button type="button" onClick={onClose} className="px-4 py-2 rounded-xl border border-slate-200 text-xs font-bold">{intro ? (ar ? 'بعدين' : 'Later') : ar ? 'إلغاء' : 'Cancel'}</button>
          <button disabled={busy} type="submit" className="px-5 py-2 rounded-xl bg-teal-700 text-white text-xs font-bold disabled:opacity-60">{ar ? 'حفظ' : 'Save'}</button>
        </div>
      </form>
    </div>
  );
};
