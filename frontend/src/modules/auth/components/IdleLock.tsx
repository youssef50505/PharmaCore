import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Lock, UserRoundCog, LogOut } from 'lucide-react';
import { apiRequest, setStoredToken } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { useSharedDeviceSettings } from '@/modules/auth/lib/sharedDevice';
import { digitsToAscii } from '@/shared/lib/countInput';
import { isRefusal } from '@/shared/api/refusal';

const ACTIVITY_EVENTS = ['pointerdown', 'pointermove', 'keydown', 'wheel', 'touchstart'];
const HEARTBEAT_MS = 30_000;
const CHECK_MS = 5_000;

/**
 * Locks the screen after the configured idle time (shared-device mode only).
 * The app underneath stays mounted, so the cart and any open form survive the lock.
 * The server closes the counted time at the last real activity, not at the moment of the lock.
 */
export const IdleLock: React.FC = () => {
  const { user, t, lang, notify, logout } = useApp();
  const cfg = useSharedDeviceSettings();
  const ar = lang === 'ar';
  const [locked, setLocked] = useState(false);
  const last = useRef(Date.now());
  const beaten = useRef(Date.now());
  const [mode, setMode] = useState<'pin' | 'password'>('pin');
  const [secret, setSecret] = useState('');
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const [holdsDrawer, setHoldsDrawer] = useState(false);

  const lock = useCallback(async () => {
    const at = new Date(last.current).toISOString();
    setLocked(true);
    setSecret('');
    setErr('');
    try {
      await apiRequest('/api/sessions/lock', { method: 'POST', body: JSON.stringify({ last_activity_at: at }) });
    } catch {
      // the screen is locked either way; the server also closes idle sessions by itself
    }
  }, []);

  useEffect(() => {
    if (!cfg.on || !user || locked) return;
    last.current = Date.now();
    const mark = () => {
      last.current = Date.now();
    };
    ACTIVITY_EVENTS.forEach((e) => window.addEventListener(e, mark, { passive: true }));
    const timer = setInterval(() => {
      const now = Date.now();
      if (now - last.current >= cfg.idleMinutes * 60_000) {
        lock();
      } else if (last.current > beaten.current && now - beaten.current >= HEARTBEAT_MS) {
        beaten.current = now;
        apiRequest('/api/sessions/heartbeat', { method: 'POST' }).catch(() => {});
      }
    }, CHECK_MS);
    return () => {
      ACTIVITY_EVENTS.forEach((e) => window.removeEventListener(e, mark));
      clearInterval(timer);
    };
  }, [cfg.on, cfg.idleMinutes, user, locked, lock]);

  // the server says this session is locked (another tab, or the sweeper): show the lock screen, keep the app state
  useEffect(() => {
    if (!cfg.on) return;
    const onLocked = () => setLocked(true);
    window.addEventListener('pharmacore:session-locked', onLocked);
    return () => window.removeEventListener('pharmacore:session-locked', onLocked);
  }, [cfg.on]);

  // while locked, the app behind the overlay must not be reachable with the keyboard or a screen reader
  useEffect(() => {
    if (!locked || !user) return;
    const behind = Array.from(document.querySelectorAll<HTMLElement>('aside, header, main')).filter((el) => !el.hasAttribute('inert'));
    behind.forEach((el) => el.setAttribute('inert', ''));
    return () => behind.forEach((el) => el.removeAttribute('inert'));
  }, [locked, user]);

  // someone who holds the drawer is reminded to hand it over before leaving
  useEffect(() => {
    if (!locked || !user) return;
    let alive = true;
    apiRequest<any>('/api/shifts/current')
      .then((r) => alive && setHoldsDrawer(!!r?.shift?.members?.some((m: any) => m.is_responsible && m.id === user.id)))
      .catch(() => alive && setHoldsDrawer(false));
    return () => {
      alive = false;
    };
  }, [locked, user]);

  // PIN is the quick way. When it is optional, start with it only for people who actually set one.
  const [hasPin, setHasPin] = useState(false);
  useEffect(() => {
    if (!locked || !user) return;
    let alive = true;
    apiRequest<any[]>('/api/auth/switch-roster')
      .then((rows) => alive && setHasPin(!!rows?.find((r) => r.id === user.id)?.has_pin))
      .catch(() => alive && setHasPin(false));
    return () => {
      alive = false;
    };
  }, [locked, user]);
  useEffect(() => {
    if (cfg.on && !cfg.pinRequired) setMode(hasPin ? 'pin' : 'password');
  }, [cfg.on, cfg.pinRequired, hasPin]);

  // someone else switched in (from the lock screen or elsewhere): the lock belongs to the
  // previous person's session, so drop it for the new person
  const userId = user?.id;
  useEffect(() => {
    setLocked(false);
    setSecret('');
    setErr('');
  }, [userId]);

  if (!cfg.on || !user || !locked) return null;

  const unlock = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!secret) return;
    setBusy(true);
    setErr('');
    try {
      const body = mode === 'pin' ? { username: user.username, pin: secret } : { username: user.username, password: secret };
      const res = await apiRequest<{ access_token?: string }>('/api/sessions/unlock', { method: 'POST', body: JSON.stringify(body) });
      if (res?.access_token) setStoredToken(res.access_token);
      last.current = beaten.current = Date.now();
      setLocked(false);
      setSecret('');
      notify(ar ? 'تم فتح القفل' : 'Unlocked', 'info');
    } catch (ex: any) {
      const m = String(ex?.message || '');
      if (ar && (isRefusal(ex, 'invalid_credentials') || /invalid credentials/i.test(m))) setErr(mode === 'pin' ? 'الـ PIN غلط. جرّب تاني.' : 'كلمة المرور غلط. جرّب تاني.');
      else setErr(m || (ar ? 'تعذر فتح القفل' : 'Could not unlock'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label={ar ? 'الشاشة مقفولة' : 'Screen locked'}
      data-testid="lock-screen"
      className="fixed inset-0 z-[100] bg-slate-900/90 backdrop-blur-md flex items-center justify-center p-4"
    >
      <form onSubmit={unlock} className="w-full max-w-sm bg-white rounded-3xl p-6 space-y-4 shadow-2xl text-center">
        <div className="mx-auto w-14 h-14 rounded-2xl bg-teal-700 flex items-center justify-center">
          <Lock className="w-7 h-7 text-white" />
        </div>
        <div>
          <div className="font-extrabold text-lg text-slate-900">{ar ? 'الشاشة مقفولة' : 'Screen locked'}</div>
          <div className="text-xs text-slate-500 mt-1">
            {ar ? 'ساعاتك وقفت. اكتب ' : 'Your counted time paused. Enter your '}
            {mode === 'pin' ? (ar ? 'الـ PIN' : 'PIN') : ar ? 'كلمة المرور' : 'password'}
            {ar ? ' عشان تكمل.' : ' to continue.'}
          </div>
        </div>
        <div className="rounded-2xl bg-slate-50 p-3">
          <div className="text-sm font-bold text-slate-900">{lang === 'ar' ? user.full_name_ar : user.full_name_en}</div>
          <div className="text-[11px] text-teal-700">{t(`role_${user.role}`)}</div>
        </div>
        {holdsDrawer && (
          <div data-testid="drawer-reminder" className="rounded-xl bg-amber-50 border border-amber-200 p-2.5 text-[11px] text-amber-900 font-semibold">
            {ar ? 'أنت المسؤول عن درج الكاش. لو هتمشي، سلّم الدرج لزميل من صفحة الشفت قبل ما تقفل.' : 'You hold the cash drawer. If you are leaving, hand it over from the Shift page first.'}
          </div>
        )}
        <input
          autoFocus
          type="password"
          inputMode={mode === 'pin' ? 'numeric' : 'text'}
          aria-label={mode === 'pin' ? 'PIN' : ar ? 'كلمة المرور' : 'Password'}
          value={secret}
          // a PIN typed on an Arabic keyboard arrives as Arabic-Indic digits; the stored PIN is ASCII
          onChange={(e) => setSecret(mode === 'pin' ? digitsToAscii(e.target.value) : e.target.value)}
          className="w-full px-4 py-3 rounded-xl border border-slate-200 text-center text-lg tracking-widest"
        />
        {err && <div role="alert" className="text-xs text-rose-600 font-semibold">{err}</div>}
        <button disabled={busy || !secret} className="w-full py-3 rounded-xl bg-teal-700 hover:bg-teal-800 disabled:opacity-50 text-white font-bold text-sm cursor-pointer">
          {ar ? 'فتح القفل' : 'Unlock'}
        </button>
        <div className="flex items-center justify-between text-xs">
          {cfg.pinRequired ? <span /> : (
            <button type="button" onClick={() => { setMode(mode === 'pin' ? 'password' : 'pin'); setSecret(''); }} className="text-slate-500 hover:text-teal-700 cursor-pointer">
              {mode === 'pin' ? (ar ? 'استخدم كلمة المرور' : 'Use password') : ar ? 'استخدم الـ PIN' : 'Use PIN'}
            </button>
          )}
          <span className="flex items-center gap-3">
            <button type="button" onClick={() => window.dispatchEvent(new Event('pharmacore:switch-user'))} className="inline-flex items-center gap-1 text-slate-500 hover:text-teal-700 cursor-pointer">
              <UserRoundCog className="w-3.5 h-3.5" />{ar ? 'تبديل المستخدم' : 'Switch user'}
            </button>
            <button type="button" onClick={logout} title={ar ? 'تسجيل خروج وإيقاف احتساب ساعاتك' : 'Sign out and stop counting your hours'} className="inline-flex items-center gap-1 text-slate-500 hover:text-rose-600 cursor-pointer">
              <LogOut className="w-3.5 h-3.5" />{ar ? 'إنهاء شغلي' : 'End my work'}
            </button>
          </span>
        </div>
      </form>
    </div>
  );
};
