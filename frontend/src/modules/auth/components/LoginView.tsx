import React, { useState } from 'react';
import { Pill, Languages, Lock, User as UserIcon, ArrowRight, Eye, EyeOff, Loader2, Sun, Moon } from 'lucide-react';
import { apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { AuthUser } from '@/shared/types';
import { refusalCode } from '@/shared/api/refusal';

const DEMO_ROLES = [
  { labelEn: 'Admin', labelAr: 'مدير النظام', user: 'admin', pass: 'admin123', descEn: 'Full access', descAr: 'صلاحيات كاملة' },
  { labelEn: 'Pharmacist', labelAr: 'صيدلي', user: 'pharmacist', pass: 'pharma123', descEn: 'POS, Meds, Finance', descAr: 'بيع، أدوية، تقارير' },
  { labelEn: 'Assistant', labelAr: 'مساعد', user: 'cashier', pass: 'cash123', descEn: 'POS & Customers', descAr: 'نقطة البيع والعملاء' },
];

/**
 * Server and network errors in plain Arabic when the screen is Arabic; English text passes through untouched.
 *
 * The refusal's own code picks the sentence, because the sign-in screen is the first thing every person sees and a
 * reworded server sentence used to drop it back to English. The old text matching stays as the fallback, for an
 * error that arrives without a code (an older server, a browser network failure).
 */
export function loginErrorText(err: any, ar: boolean): string {
  const msg = typeof err === 'string' ? err : String(err?.message ?? '');
  if (!ar) return msg || 'Login failed';
  const m = msg || '';
  const code = refusalCode(err);
  if (code === 'login_throttled') {
    const secs = m.match(/(\d+)/);
    return secs ? `محاولات غلط كتير. جرّب تاني بعد ${secs[1]} ثانية.` : 'محاولات غلط كتير. جرّب تاني بعد شوية.';
  }
  if (code === 'invalid_credentials') return 'اسم المستخدم أو كلمة المرور غلط.';
  if (code === 'no_accounts_yet') return m || 'لسه مفيش حسابات على النظام ده. اعمل حساب المالك الأول (معالج الإعداد الأول أو PHARMACORE_ADMIN_PASSWORD).';
  if (code === 'account_deactivated' || code === 'user_inactive') return 'الحساب ده موقوف. كلّم المدير.';
  const wait = m.match(/Try again in (\d+) seconds/i);
  if (wait) return `محاولات غلط كتير. جرّب تاني بعد ${wait[1]} ثانية.`;
  if (/invalid username or password/i.test(m)) return 'اسم المستخدم أو كلمة المرور غلط.';
  if (/deactivated/i.test(m)) return 'الحساب ده موقوف. كلّم المدير.';
  if (/failed to fetch|networkerror|load failed/i.test(m)) return 'مفيش اتصال بالسيرفر. اتأكد من النت وجرّب تاني.';
  if (/request failed \(5\d\d\)/i.test(m)) return 'حصلت مشكلة في السيرفر. جرّب تاني بعد شوية.';
  return m || 'فشل تسجيل الدخول.';
}

// demoMode is required and has no default: callers must pass the server's explicit decision.
export const LoginView: React.FC<{ demoMode: boolean }> = ({ demoMode }) => {
  const { lang, toggleLang, theme, toggleTheme, t, loginSuccess, notify } = useApp();
  // A real pharmacy (demo data off) gets a blank form and no demo tiles: the seeded
  // admin/admin123 exists only in demo mode, so prefilling it there just misleads.
  const [username, setUsername] = useState(demoMode ? 'admin' : '');
  const [password, setPassword] = useState(demoMode ? 'admin123' : '');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [showPw, setShowPw] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError('');
    setLoading(true);
    try {
      const res = await apiRequest<{ access_token: string; user: AuthUser }>('/api/auth/login', {
        method: 'POST',
        body: JSON.stringify({ username, password }),
      });
      loginSuccess(res.access_token, res.user);
      notify(lang === 'ar' ? `مرحباً ${res.user.full_name_ar}` : `Welcome back, ${res.user.full_name_en}`, 'success');
    } catch (err: any) {
      setError(loginErrorText(err, lang === 'ar'));
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="min-h-screen bg-slate-950 flex flex-col lg:flex-row">
      {/* Brand panel: one flat token surface, no glow, no invented numbers */}
      <div className="order-2 lg:order-1 lg:w-1/2 bg-clinical-800 text-white p-8 lg:p-14 flex flex-col justify-between gap-10">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-3">
            <div className="w-11 h-11 rounded-2xl bg-clinical-700 flex items-center justify-center">
              <Pill className="w-6 h-6 text-teal-200" />
            </div>
            <div>
              <h1 className="text-xl font-bold tracking-tight">{t('appName')}</h1>
              <p className="text-xs text-teal-100/80">{t('appSubtitle')}</p>
            </div>
          </div>
          <button
            type="button"
            onClick={toggleLang}
            className="hidden lg:inline-flex items-center gap-2 px-3.5 py-2 rounded-xl bg-white/10 hover:bg-white/20 active:bg-white/25 text-xs font-semibold transition-colors cursor-pointer"
          >
            <Languages className="w-4 h-4" />
            {lang === 'en' ? 'العربية (RTL)' : 'English (LTR)'}
          </button>
        </div>

        <div className="hidden lg:block max-w-xl">
          <h2 className="text-3xl lg:text-4xl font-extrabold leading-tight mb-6">
            {lang === 'ar'
              ? 'من المشتريات والمخزون إلى الكاشير والتقارير، في مكان واحد'
              : 'Purchasing, stock, the till and the books, in one place.'}
          </h2>
          <ul className="space-y-4 text-teal-50/90 text-base leading-relaxed">
            <li className="border-s-2 border-teal-300/60 ps-4">
              {lang === 'ar' ? 'كاشير سريع بالباركود' : 'A fast barcode till'}
            </li>
            <li className="border-s-2 border-teal-300/60 ps-4">
              {lang === 'ar' ? 'بيع الأقرب صلاحية أولاً (FEFO) ومنع المنتهي تلقائياً' : 'Sells the earliest-expiry batch first (FEFO) and blocks expired stock'}
            </li>
            <li className="border-s-2 border-teal-300/60 ps-4">
              {lang === 'ar' ? 'موردين وعملاء وفروع وموظفين وحسابات' : 'Suppliers, customers, branches, staff and accounts'}
            </li>
          </ul>
        </div>

        <div className="text-xs text-teal-100/70">
          {lang === 'ar' ? '© 2026 فارما كور — نظام إدارة الصيدليات' : '© 2026 PharmaCore Pharmacy Management System'}
        </div>
      </div>

      {/* Right Login Form */}
      <div className="order-1 lg:order-2 lg:w-1/2 bg-slate-50 flex items-center justify-center p-6 sm:p-12">
        <div className="w-full max-w-md bg-white rounded-3xl border border-slate-200 p-8">
          <div className="mb-6">
            <div className="flex items-center justify-between gap-2 mb-3">
              <button
                type="button"
                onClick={toggleLang}
                className="lg:hidden inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-slate-100 hover:bg-slate-200 active:bg-slate-300 text-slate-700 text-xs font-semibold cursor-pointer"
              >
                <Languages className="w-3.5 h-3.5" />
                {lang === 'en' ? 'العربية (RTL)' : 'English (LTR)'}
              </button>
              <button
                type="button"
                onClick={toggleTheme}
                data-testid="login-theme-toggle"
                title={
                  theme === 'dark'
                    ? (lang === 'ar' ? 'الوضع النهاري' : 'Light mode')
                    : (lang === 'ar' ? 'الوضع الليلي' : 'Dark mode')
                }
                aria-label={
                  theme === 'dark'
                    ? (lang === 'ar' ? 'الوضع النهاري' : 'Light mode')
                    : (lang === 'ar' ? 'الوضع الليلي' : 'Dark mode')
                }
                aria-pressed={theme === 'dark'}
                className="ms-auto inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-slate-100 hover:bg-slate-200 active:bg-slate-300 text-slate-700 text-xs font-semibold transition-colors cursor-pointer"
              >
                {theme === 'dark' ? <Sun className="w-3.5 h-3.5 text-amber-400" /> : <Moon className="w-3.5 h-3.5 text-teal-700" />}
                <span>{theme === 'dark' ? (lang === 'ar' ? 'الوضع النهاري' : 'Light mode') : (lang === 'ar' ? 'الوضع الليلي' : 'Dark mode')}</span>
              </button>
            </div>
            <h2 className="text-2xl font-bold text-slate-900">{t('loginTitle')}</h2>
            <p className="text-sm text-slate-500 mt-1">{t('loginSubtitle')}</p>
          </div>

          {error && (
            <div role="alert" className="mb-4 p-3 rounded-xl bg-rose-50 border border-rose-200 text-rose-700 text-sm font-medium">
              {error}
            </div>
          )}

          <form onSubmit={handleSubmit} className="space-y-4">
            <div>
              <label htmlFor="login-username" className="block text-xs font-semibold text-slate-700 mb-1.5">{t('username')}</label>
              <div className="relative">
                <UserIcon className="w-4 h-4 text-slate-400 absolute start-3.5 top-1/2 -translate-y-1/2" />
                <input
                  id="login-username"
                  type="text"
                  autoComplete="username"
                  autoCapitalize="none"
                  autoCorrect="off"
                  spellCheck={false}
                  autoFocus
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                  className="w-full ps-10 pe-4 py-2.5 rounded-xl border border-slate-300 focus:border-teal-600 focus:ring-2 focus:ring-teal-500/20 outline-none text-sm"
                  required
                />
              </div>
            </div>

            <div>
              <label htmlFor="login-password" className="block text-xs font-semibold text-slate-700 mb-1.5">{t('password')}</label>
              <div className="relative">
                <Lock className="w-4 h-4 text-slate-400 absolute start-3.5 top-1/2 -translate-y-1/2" />
                <input
                  id="login-password"
                  type={showPw ? 'text' : 'password'}
                  autoComplete="current-password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  className="w-full ps-10 pe-11 py-2.5 rounded-xl border border-slate-300 focus:border-teal-600 focus:ring-2 focus:ring-teal-500/20 outline-none text-sm"
                  required
                />
                <button
                  type="button"
                  onClick={() => setShowPw((v) => !v)}
                  aria-label={showPw ? (lang === 'ar' ? 'إخفاء كلمة المرور' : 'Hide password') : (lang === 'ar' ? 'إظهار كلمة المرور' : 'Show password')}
                  aria-pressed={showPw}
                  className="absolute end-2 top-1/2 -translate-y-1/2 p-1.5 rounded-lg text-slate-400 hover:text-slate-700 cursor-pointer"
                >
                  {showPw ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                </button>
              </div>
            </div>

            <button
              type="submit"
              disabled={loading}
              aria-busy={loading}
              className="w-full py-3 rounded-xl bg-teal-700 hover:bg-teal-800 active:bg-teal-900 disabled:opacity-60 text-white font-semibold text-sm flex items-center justify-center gap-2 transition-colors cursor-pointer"
            >
              {loading ? (lang === 'ar' ? 'جارٍ الدخول...' : 'Signing in...') : t('signIn')}
              {loading ? <Loader2 className="w-4 h-4 motion-safe:animate-spin" /> : <ArrowRight className="w-4 h-4 rtl:rotate-180" />}
            </button>
          </form>

          {demoMode && <div className="mt-7 pt-6 border-t border-slate-200">
            <div className="text-xs font-semibold text-slate-500 mb-3">{t('demoAccounts')}</div>
            <div className="grid grid-cols-2 gap-2.5">
              {DEMO_ROLES.map((r) => (
                <button
                  key={r.user}
                  type="button"
                  onClick={() => {
                    setUsername(r.user);
                    setPassword(r.pass);
                  }}
                  className={`p-2.5 rounded-xl border text-start transition cursor-pointer ${
                    username === r.user
                      ? 'border-teal-600 bg-teal-50/70'
                      : 'border-slate-200 hover:border-teal-300 hover:bg-slate-50'
                  }`}
                >
                  <div className="text-xs font-bold text-slate-800">{lang === 'ar' ? r.labelAr : r.labelEn}</div>
                  <div className="text-[11px] text-slate-500 mt-0.5">{lang === 'ar' ? r.descAr : r.descEn}</div>
                  <div className="text-[10px] font-mono text-teal-700 mt-1">{r.user} / {r.pass}</div>
                </button>
              ))}
            </div>
          </div>}
        </div>
      </div>
    </div>
  );
};

