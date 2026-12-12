import React, { useEffect, useState } from 'react';
import { Delete, KeyRound, X } from 'lucide-react';
import { apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { useDialogA11y } from '@/shared/hooks/useDialogA11y';

interface RosterRow {
  id: number;
  full_name_en: string;
  full_name_ar: string;
  role: string;
  has_pin: boolean;
  needs_credential?: boolean;
  pin_only?: boolean;
}

const PAD = ['1', '2', '3', '4', '5', '6', '7', '8', '9'];

// Quick user switch for the shared pharmacy computer: pick your name, type your PIN, you are in.
export const SwitchUserModal: React.FC<{ onClose: () => void }> = ({ onClose }) => {
  const { user, lang, t, pick, switchUser, notify } = useApp();
  const dlgRef = useDialogA11y<HTMLDivElement>(onClose); // Esc to close, focus trap, focus back to opener
  const ar = lang === 'ar';
  const [roster, setRoster] = useState<RosterRow[]>([]);
  const [target, setTarget] = useState<RosterRow | null>(null);
  const [pin, setPin] = useState('');
  const [password, setPassword] = useState('');
  const [usePassword, setUsePassword] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    apiRequest<RosterRow[]>('/api/auth/switch-roster').then(setRoster).catch((e) => setError(e.message));
  }, []);

  const choose = (r: RosterRow) => {
    setTarget(r);
    setPin('');
    setPassword('');
    setError('');
    setUsePassword(!r.has_pin);
    if (r.needs_credential === false) void doSwitch(r, {}); // setting off, plain employee: one tap
  };

  const doSwitch = async (who: RosterRow, cred: { pin?: string; password?: string }) => {
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      await switchUser(who.id, cred);
      notify(ar ? `مرحباً ${who.full_name_ar}` : `Welcome, ${who.full_name_en}`);
      onClose();
    } catch (err: any) {
      setError(err.message);
      setPin('');
      setBusy(false);
    }
  };

  const submit = (e?: React.FormEvent) => {
    e?.preventDefault();
    if (target) void doSwitch(target, usePassword ? { password } : { pin });
  };

  const press = (d: string) => setPin((p) => (p.length < 8 ? p + d : p));
  const others = roster.filter((r) => r.id !== user?.id);

  return (
    <div ref={dlgRef} className="fixed inset-0 bg-slate-900/60 z-[110] flex items-center justify-center p-4" role="dialog" aria-modal="true" aria-label={ar ? 'تبديل المستخدم' : 'Switch user'}>
      <div className="bg-white rounded-3xl w-full max-w-md p-6 shadow-2xl space-y-4">
        <div className="flex justify-between items-center">
          <h3 className="font-bold text-lg">{ar ? 'مين اللي هيشتغل؟' : 'Who is working now?'}</h3>
          <button type="button" onClick={onClose} aria-label={ar ? 'إغلاق' : 'Close'}><X className="w-5 h-5" /></button>
        </div>
        {user && (
          <p className="text-xs text-slate-500">
            {ar ? 'شغال حاليا: ' : 'Currently on: '}
            <b className="text-slate-800">{pick(user.full_name_en, user.full_name_ar)}</b>
          </p>
        )}

        {!target && (
          <div className="grid grid-cols-2 gap-2 max-h-80 overflow-y-auto">
            {others.map((r) => (
              <button
                key={r.id}
                type="button"
                onClick={() => choose(r)}
                className="text-start px-3 py-3 rounded-2xl border border-slate-200 hover:border-teal-600 hover:bg-teal-50 transition cursor-pointer"
              >
                <div className="text-sm font-bold truncate">{pick(r.full_name_en, r.full_name_ar)}</div>
                <div className="text-[11px] text-teal-700">{t(`role_${r.role}`)}</div>
              </button>
            ))}
            {others.length === 0 && !error && <p className="text-sm text-slate-500 col-span-2">{ar ? 'لا يوجد مستخدمون تانيين' : 'No other users'}</p>}
          </div>
        )}

        {target && (
          <form onSubmit={submit} className="space-y-3">
            <div className="flex items-center justify-between">
              <div>
                <div className="font-bold">{pick(target.full_name_en, target.full_name_ar)}</div>
                <div className="text-[11px] text-teal-700">{t(`role_${target.role}`)}</div>
              </div>
              <button type="button" onClick={() => setTarget(null)} className="text-xs text-slate-500 underline">{ar ? 'رجوع' : 'Back'}</button>
            </div>
            {usePassword ? (
              <input
                autoFocus
                type="password"
                autoComplete="current-password"
                aria-label={ar ? 'كلمة المرور' : 'Password'}
                placeholder={ar ? 'كلمة المرور' : 'Password'}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className="w-full px-3 py-2.5 rounded-xl border border-slate-200 text-sm"
              />
            ) : (
              <>
                <div className="flex justify-center gap-2 h-6" aria-label={ar ? 'الرقم السري' : 'PIN'} data-testid="pin-dots">
                  {Array.from({ length: Math.max(4, pin.length) }).map((_, i) => (
                    <span key={i} className={`w-3.5 h-3.5 rounded-full border-2 ${i < pin.length ? 'bg-teal-700 border-teal-700' : 'border-slate-300'}`} />
                  ))}
                </div>
                <div className="grid grid-cols-3 gap-2" dir="ltr" style={{ direction: 'ltr' }}>
                  {PAD.map((d) => (
                    <button key={d} type="button" onClick={() => press(d)} className="py-3 rounded-2xl bg-slate-100 hover:bg-slate-200 text-lg font-bold cursor-pointer">{d}</button>
                  ))}
                  <button type="button" onClick={() => setPin('')} className="py-3 rounded-2xl bg-slate-50 text-xs font-bold text-slate-500 cursor-pointer">{ar ? 'مسح' : 'Clear'}</button>
                  <button type="button" onClick={() => press('0')} className="py-3 rounded-2xl bg-slate-100 hover:bg-slate-200 text-lg font-bold cursor-pointer">0</button>
                  <button type="button" aria-label={ar ? 'حذف رقم' : 'Backspace'} onClick={() => setPin((p) => p.slice(0, -1))} className="py-3 rounded-2xl bg-slate-50 flex items-center justify-center cursor-pointer"><Delete className="w-5 h-5 text-slate-500" /></button>
                </div>
              </>
            )}
            {error && <p role="alert" className="text-xs text-rose-600 font-medium">{error}</p>}
            <button
              type="submit"
              disabled={busy || (usePassword ? !password : pin.length < 4)}
              className="w-full py-2.5 rounded-xl bg-teal-700 text-white text-sm font-bold disabled:opacity-50 cursor-pointer"
            >
              {ar ? 'دخول' : 'Enter'}
            </button>
            {target.has_pin && !target.pin_only && (
              <button type="button" onClick={() => { setUsePassword((v) => !v); setError(''); }} className="w-full text-xs text-slate-500 underline cursor-pointer">
                {usePassword ? (ar ? 'استخدم الرقم السري' : 'Use PIN instead') : (ar ? 'استخدم كلمة المرور' : 'Use password instead')}
              </button>
            )}
            {!target.has_pin && (
              <p className="text-[11px] text-slate-500 flex items-center gap-1"><KeyRound className="w-3 h-3" />{ar ? 'لا يوجد رقم سري بعد. ادخل بكلمة المرور وبعدين اعمل رقمك من القائمة.' : 'No PIN yet. Sign in with the password, then set a PIN from the menu.'}</p>
            )}
          </form>
        )}
        {!target && error && <p role="alert" className="text-xs text-rose-600">{error}</p>}
      </div>
    </div>
  );
};
