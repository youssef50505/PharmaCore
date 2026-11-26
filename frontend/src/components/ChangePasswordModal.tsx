import React, { useEffect, useRef, useState } from 'react';
import { X } from 'lucide-react';
import { apiRequest } from '../api';
import { useApp } from '../context/AppContext';

export const ChangePasswordModal: React.FC<{ onClose: () => void }> = ({ onClose }) => {
  const { lang, notify } = useApp();
  const ar = lang === 'ar';
  const [current, setCurrent] = useState('');
  const [next, setNext] = useState('');
  const [again, setAgain] = useState('');
  const [busy, setBusy] = useState(false);
  const firstRef = useRef<HTMLInputElement>(null);

  const closeRef = useRef(onClose);
  closeRef.current = onClose;

  useEffect(() => {
    firstRef.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') closeRef.current();
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, []);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (next !== again) {
      notify(ar ? 'كلمتا المرور الجديدتان غير متطابقتين' : 'The new passwords do not match', 'error');
      return;
    }
    setBusy(true);
    try {
      await apiRequest('/api/auth/change-password', { method: 'POST', body: JSON.stringify({ current_password: current, new_password: next }) });
      notify(ar ? 'تم تغيير كلمة المرور' : 'Password changed');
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
      <form role="dialog" aria-modal="true" aria-labelledby="pw-title" onSubmit={submit} className="bg-white rounded-3xl w-full max-w-sm p-6 shadow-2xl space-y-3">
        <div className="flex justify-between items-center">
          <h3 id="pw-title" className="font-bold">{ar ? 'تغيير كلمة المرور' : 'Change password'}</h3>
          <button type="button" onClick={onClose} aria-label={ar ? 'إغلاق' : 'Close'}><X className="w-5 h-5" /></button>
        </div>
        <input ref={firstRef} aria-label={ar ? 'كلمة المرور الحالية' : 'Current password'} required type="password" autoComplete="current-password" placeholder={ar ? 'كلمة المرور الحالية' : 'Current password'} value={current} onChange={(e) => setCurrent(e.target.value)} className={input} />
        <input aria-label={ar ? 'كلمة المرور الجديدة' : 'New password'} required minLength={8} type="password" autoComplete="new-password" placeholder={ar ? 'كلمة المرور الجديدة (8 أحرف على الأقل)' : 'New password (min 8 characters)'} value={next} onChange={(e) => setNext(e.target.value)} className={input} />
        <input aria-label={ar ? 'أعد كتابة كلمة المرور الجديدة' : 'Repeat new password'} required minLength={8} type="password" autoComplete="new-password" placeholder={ar ? 'أعد كتابة الجديدة' : 'Repeat new password'} value={again} onChange={(e) => setAgain(e.target.value)} className={input} />
        <div className="flex justify-end gap-2 pt-1">
          <button type="button" onClick={onClose} className="px-4 py-2 rounded-xl border border-slate-200 text-xs font-bold">{ar ? 'إلغاء' : 'Cancel'}</button>
          <button disabled={busy} type="submit" className="px-5 py-2 rounded-xl bg-teal-700 text-white text-xs font-bold disabled:opacity-60">{ar ? 'حفظ' : 'Save'}</button>
        </div>
      </form>
    </div>
  );
};
