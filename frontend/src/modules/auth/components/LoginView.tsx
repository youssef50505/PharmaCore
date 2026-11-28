import React, { useState } from 'react';
import { ShieldCheck, Pill, Languages, Lock, User as UserIcon, ArrowRight, Eye, EyeOff, Loader2, Sun, Moon } from 'lucide-react';
import { apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { AuthUser } from '@/shared/types';

const DEMO_ROLES = [
  { labelEn: 'Admin', labelAr: 'مدير النظام', user: 'admin', pass: 'admin123', descEn: 'Full access', descAr: 'صلاحيات كاملة' },
  { labelEn: 'Pharmacist', labelAr: 'صيدلي', user: 'pharmacist', pass: 'pharma123', descEn: 'POS, Meds, Finance', descAr: 'بيع، أدوية، تقارير' },
  { labelEn: 'Assistant', labelAr: 'مساعد', user: 'cashier', pass: 'cash123', descEn: 'POS & Customers', descAr: 'نقطة البيع والعملاء' },
];

/** Server and network errors in plain Arabic when the screen is Arabic; English text passes through untouched. */
export function loginErrorText(msg: string, ar: boolean): string {
  if (!ar) return msg || 'Login failed';
  const m = msg || '';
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
      setError(loginErrorText(err?.message || '', lang === 'ar'));
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="min-h-screen bg-slate-950 flex flex-col lg:flex-row">
      {/* Left Brand Panel */}
      <div className="order-2 lg:order-1 lg:w-1/2 bg-gradient-to-br from-teal-900 via-emerald-900 to-slate-950 text-white p-8 lg:p-14 flex flex-col justify-between relative overflow-hidden">
        <div className="absolute -top-24 -end-24 w-96 h-96 rounded-full bg-teal-400/10 blur-3xl pointer-events-none" />
        <div className="absolute -bottom-24 -start-24 w-96 h-96 rounded-full bg-emerald-400/10 blur-3xl pointer-events-none" />

        <div className="relative z-10 flex items-center justify-between">
          <div className="flex items-center gap-3">
            <div className="w-11 h-11 rounded-2xl bg-teal-500/20 border border-teal-400/30 flex items-center justify-center">
              <Pill className="w-6 h-6 text-teal-300" />
            </div>
            <div>
              <h1 className="text-xl font-bold tracking-tight">{t('appName')}</h1>
              <p className="text-xs text-teal-200/80">{t('appSubtitle')}</p>
            </div>
          </div>
          <button
            type="button"
            onClick={toggleLang}
            className="hidden lg:inline-flex items-center gap-2 px-3.5 py-2 rounded-xl bg-white/10 hover:bg-white/20 text-xs font-semibold transition cursor-pointer"
          >
            <Languages className="w-4 h-4" />
            {lang === 'en' ? 'العربية (RTL)' : 'English (LTR)'}
          </button>
        </div>

        <div className="relative z-10 my-12 hidden lg:block">
          <span className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-teal-400/15 border border-teal-400/30 text-teal-200 text-xs font-semibold mb-4">
            <ShieldCheck className="w-3.5 h-3.5" />
            {lang === 'ar' ? 'الإصدار الأول • نظام إدارة الصيدليات المتكامل' : 'Version 1.0 • Complete Pharmacy Operations Suite'}
          </span>
          <h2 className="text-3xl lg:text-4xl font-extrabold leading-tight mb-4">
            {lang === 'ar'
              ? 'إدارة احترافية للصيدلية من المشتريات والمخزون حتى الكاشير والتقارير'
              : 'Run every pharmacy workflow with clinical precision and FEFO safety.'}
          </h2>
          <p className="text-teal-100/80 text-sm lg:text-base max-w-xl leading-relaxed">
            {lang === 'ar'
              ? 'نقطة بيع سريعة بالباركود، صرف تلقائي وفقاً لأقرب صلاحية (FEFO)، حظر فوري للأدوية المنتهية، إدارة الموردين والعملاء والفروع، وتقارير مالية جاهزة للتصدير.'
              : 'High-speed barcode POS, automatic FEFO batch allocation, strict expired-stock protection, supplier purchasing, patient loyalty, multi-branch transfers, and instant PDF/Excel reporting.'}
          </p>

          <div className="grid grid-cols-2 sm:grid-cols-3 gap-3 mt-8">
            {[
              { n: '14', lEn: 'Core Modules', lAr: 'وحدة متكاملة' },
              { n: 'FEFO', lEn: 'Expiry Protection', lAr: 'حماية الصلاحية' },
              { n: 'EGP', lEn: 'AR / EN Bilingual', lAr: 'عربي / إنجليزي' },
            ].map((item) => (
              <div key={item.n} className="p-3.5 rounded-2xl bg-white/5 border border-white/10">
                <div className="text-xl font-bold text-teal-300">{item.n}</div>
                <div className="text-xs text-slate-300 mt-0.5">{lang === 'ar' ? item.lAr : item.lEn}</div>
              </div>
            ))}
          </div>
        </div>

        <div className="relative z-10 text-xs text-teal-200/60">
          {lang === 'ar' ? '© 2026 فارما كور — نظام إدارة الصيدليات' : '© 2026 PharmaCore Pharmacy Management System'}
        </div>
      </div>

      {/* Right Login Form */}
      <div className="order-1 lg:order-2 lg:w-1/2 bg-slate-50 flex items-center justify-center p-6 sm:p-12">
        <div className="w-full max-w-md bg-white rounded-3xl shadow-xl border border-slate-200/70 p-8">
          <div className="mb-6">
            <div className="flex items-center justify-between gap-2 mb-3">
              <button
                type="button"
                onClick={toggleLang}
                className="lg:hidden inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-slate-100 hover:bg-slate-200 text-slate-700 text-xs font-semibold cursor-pointer"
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
                className="ms-auto inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-slate-100 hover:bg-slate-200 text-slate-700 text-xs font-semibold transition cursor-pointer"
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
              className="w-full py-3 rounded-xl bg-teal-700 hover:bg-teal-800 disabled:opacity-60 text-white font-semibold text-sm flex items-center justify-center gap-2 transition shadow-sm cursor-pointer"
            >
              {loading ? (lang === 'ar' ? 'جارٍ الدخول...' : 'Signing in...') : t('signIn')}
              {loading ? <Loader2 className="w-4 h-4 animate-spin" /> : <ArrowRight className="w-4 h-4 rtl:rotate-180" />}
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

