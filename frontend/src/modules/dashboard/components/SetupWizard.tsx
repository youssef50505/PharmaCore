import React, { useState } from 'react';
import { Pill, Store, UserCog, Coins, ArrowRight, ArrowLeft, Loader2, Eye, EyeOff, DatabaseBackup } from 'lucide-react';
import { apiRequest } from '@/shared/api/api';
import { getSetupCode, setSetupCode, setupHeaders } from '@/modules/dashboard/components/setupCode';
import { useApp } from '@/shared/state/AppContext';
import { AuthUser } from '@/shared/types';
import { FirstRunRestore } from '@/modules/dashboard/components/FirstRunRestore';
import { digitsToAscii } from '@/shared/lib/countInput';
import { isRefusal } from '@/shared/api/refusal';

/** The tax field is typed on an Arabic or an English keyboard; the server only takes ASCII digits.
 *  Empty means "no tax" (the field's own label says 0 = none), never an empty string the server refuses. */
const taxRateForServer = (raw: string): string => digitsToAscii(raw).replace(/[\s٪%]/g, '') || '0';

/** Text fields are sent trimmed (the form validates the trimmed value); the password is sent exactly as typed. */
const trimmedForm = <T extends Record<string, string>>(f: T): T =>
  Object.fromEntries(Object.entries(f).map(([k, v]) => [k, k === 'owner_password' ? v : v.trim()])) as T;

/** First-run setup wizard: shown instead of the login screen when /api/setup/state says the
 * database is empty (fresh production deployment). Creates the pharmacy, first branch and owner
 * account through POST /api/setup/bootstrap (one-shot on the server), then signs the owner in. */
export const SetupWizard: React.FC = () => {
  const { lang, loginSuccess, notify } = useApp();
  const ar = lang === 'ar';
  const [step, setStep] = useState(0);
  const [restoreMode, setRestoreMode] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [showPw, setShowPw] = useState(false);
  // The code the server printed in its console (#1975): without it the first write is refused.
  const [setupCode, setSetupCodeState] = useState(getSetupCode());
  const [f, setF] = useState({
    pharmacy_name_ar: '', pharmacy_name_en: '',
    branch_name_ar: 'الفرع الرئيسي', branch_name_en: 'Main Branch',
    owner_username: '', owner_full_name_ar: '', owner_full_name_en: '', owner_password: '',
    currency: 'EGP', currency_symbol_ar: 'ج.م', tax_rate: '0', working_hours: '',
  });
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement>) => setF({ ...f, [k]: e.target.value });

  const steps = [
    { icon: Store, titleAr: 'بيانات الصيدلية والفرع', titleEn: 'Pharmacy & branch' },
    { icon: UserCog, titleAr: 'حساب المالك', titleEn: 'Owner account' },
    { icon: Coins, titleAr: 'العملة والضريبة وساعات العمل', titleEn: 'Currency, tax & hours' },
  ];

  const stepValid = [
    f.pharmacy_name_ar.trim() && f.pharmacy_name_en.trim() && f.branch_name_ar.trim() && f.branch_name_en.trim(),
    /^[a-zA-Z0-9_.-]{3,60}$/.test(f.owner_username.trim()) && f.owner_full_name_ar.trim() && f.owner_full_name_en.trim() && f.owner_password.length >= 8,
    f.currency.trim() && f.currency_symbol_ar.trim() && /^\d+(\.\d+)?$/.test(taxRateForServer(f.tax_rate)),
  ][step];
  const taxRateTyped = f.tax_rate.trim() !== '';
  const taxRateBad = taxRateTyped && !/^\d+(\.\d+)?$/.test(taxRateForServer(f.tax_rate));

  const submit = async () => {
    setError('');
    setLoading(true);
    try {
      await apiRequest('/api/setup/bootstrap', { method: 'POST', headers: setupHeaders(), body: JSON.stringify({ ...trimmedForm(f), tax_rate: taxRateForServer(f.tax_rate) }) });
      const res = await apiRequest<{ access_token: string; user: AuthUser }>('/api/auth/login', {
        method: 'POST',
        body: JSON.stringify({ username: f.owner_username.trim(), password: f.owner_password }),
      });
      loginSuccess(res.access_token, res.user);
      notify(ar ? 'تم إعداد الصيدلية بنجاح. أهلاً بيك!' : 'Setup complete. Welcome!', 'success');
    } catch (err: any) {
      const m = String(err?.message || '');
      setError(ar
        ? (isRefusal(err, 'setup_already_done') ? 'الإعداد اتعمل قبل كده. سجّل دخولك من صفحة الدخول.' : 'حصلت مشكلة أثناء الإعداد. راجع البيانات وجرّب تاني.')
        : (m || 'Setup failed'));
    } finally {
      setLoading(false);
    }
  };

  const field = (labelAr: string, labelEn: string, key: keyof typeof f, opts: any = {}) => (
    <label className="block">
      <span className="block text-sm font-semibold text-slate-300 mb-1">{ar ? labelAr : labelEn}</span>
      <input
        value={f[key]}
        onChange={set(key)}
        type={opts.type || 'text'}
        dir={opts.dir || 'auto'}
        className="w-full rounded-xl bg-slate-800 border border-slate-700 text-white px-4 py-2.5 focus:outline-none focus:border-teal-500"
        placeholder={ar ? labelAr : labelEn}
      />
    </label>
  );

  return (
    <div className="min-h-screen bg-slate-950 flex items-center justify-center p-4">
      <div className="w-full max-w-lg bg-slate-900 rounded-3xl border border-slate-800 p-8 text-white shadow-2xl">
        <div className="flex items-center gap-3 mb-2">
          <div className="w-11 h-11 rounded-2xl bg-teal-600 flex items-center justify-center"><Pill size={22} /></div>
          <div>
            <h1 className="text-xl font-bold">{ar ? 'إعداد الصيدلية لأول مرة' : 'First-run pharmacy setup'}</h1>
            <p className="text-slate-400 text-sm">{ar ? '٣ خطوات وتشتغل' : 'Three quick steps and you are running'}</p>
            {!restoreMode && (
              <button onClick={() => setRestoreMode(true)}
                className="mt-1 inline-flex items-center gap-1 text-xs text-teal-400 hover:text-teal-300"
                data-testid="first-run-open-restore">
                <DatabaseBackup size={13} /> {ar ? 'عندك نسخة احتياطية؟ استرجعها من هنا' : 'Have a backup? Restore it here'}
              </button>
            )}
          </div>
        </div>

        {restoreMode ? (
          <div className="mt-5"><FirstRunRestore onBack={() => setRestoreMode(false)} /></div>
        ) : (<>
        <div className="flex gap-2 my-5" aria-hidden="true">
          {steps.map((s, i) => (
            <div key={i} className={`h-1.5 flex-1 rounded-full ${i <= step ? 'bg-teal-500' : 'bg-slate-700'}`} />
          ))}
        </div>
        <h2 className="font-bold text-teal-400 mb-4">{ar ? steps[step].titleAr : steps[step].titleEn}</h2>

        <label className="block mb-3">
          <span className="block text-sm font-semibold text-slate-300 mb-1">
            {ar ? 'كود الإعداد (من كونسول السيرفر)' : 'Setup code (from the server console)'}
          </span>
          <input
            value={setupCode}
            onChange={(e) => { setSetupCodeState(e.target.value); setSetupCode(e.target.value); }}
            dir="ltr"
            autoComplete="off"
            spellCheck={false}
            className="w-full rounded-xl bg-slate-800 border border-slate-700 text-white px-4 py-2.5 font-mono focus:outline-none focus:border-teal-500"
          />
          <span className="block text-xs text-slate-400 mt-1">
            {ar
              ? 'الكود بيظهر مرة واحدة في الشاشة السوداء (كونسول السيرفر) أول ما السيرفر يقوم، ومحتاج مرة واحدة بس. لو مش لاقيه، اسأل اللي ركّب السيرفر.'
              : 'The code is printed once in the server console when the server starts, and it is needed once. If you cannot find it, ask whoever installed the server.'}
          </span>
        </label>
        <div className="space-y-3">
          {step === 0 && (<>
            {field('اسم الصيدلية بالعربي', 'Pharmacy name (Arabic)', 'pharmacy_name_ar')}
            {field('اسم الصيدلية بالإنجليزي', 'Pharmacy name (English)', 'pharmacy_name_en', { dir: 'ltr' })}
            {field('اسم الفرع الأول بالعربي', 'First branch (Arabic)', 'branch_name_ar')}
            {field('اسم الفرع الأول بالإنجليزي', 'First branch (English)', 'branch_name_en', { dir: 'ltr' })}
          </>)}
          {step === 1 && (<>
            {field('اسم المستخدم', 'Username', 'owner_username', { dir: 'ltr' })}
            {f.owner_username.trim() && !/^[a-zA-Z0-9_.-]{3,60}$/.test(f.owner_username.trim()) && (
              <p data-testid="username-hint" className="text-xs text-amber-400 -mt-1">{ar ? 'اسم المستخدم بحروف إنجليزي وأرقام بس (3 حروف على الأقل)، من غير مسافات. مثال: ahmed.nour' : 'Username: English letters, digits, dot, dash or underscore only, at least 3 characters, no spaces.'}</p>
            )}
            {field('اسم المالك بالعربي', 'Owner name (Arabic)', 'owner_full_name_ar')}
            {field('اسم المالك بالإنجليزي', 'Owner name (English)', 'owner_full_name_en', { dir: 'ltr' })}
            <label className="block">
              <span className="block text-sm font-semibold text-slate-300 mb-1">{ar ? 'كلمة المرور (8 حروف على الأقل)' : 'Password (min 8 chars)'}</span>
              <div className="relative">
                <input
                  value={f.owner_password}
                  onChange={set('owner_password')}
                  type={showPw ? 'text' : 'password'}
                  dir="ltr"
                  className="w-full rounded-xl bg-slate-800 border border-slate-700 text-white px-4 py-2.5 pe-11 focus:outline-none focus:border-teal-500"
                />
                <button type="button" onClick={() => setShowPw(!showPw)} aria-label={ar ? 'إظهار كلمة المرور' : 'Show password'}
                  className="absolute end-3 top-1/2 -translate-y-1/2 text-slate-400 hover:text-white">
                  {showPw ? <EyeOff size={18} /> : <Eye size={18} />}
                </button>
              </div>
            </label>
          </>)}
          {step === 2 && (<>
            <div className="grid grid-cols-2 gap-3">
              {field('العملة (مثال EGP)', 'Currency (e.g. EGP)', 'currency', { dir: 'ltr' })}
              {field('رمز العملة بالعربي', 'Currency symbol (Arabic)', 'currency_symbol_ar')}
            </div>
            {field('نسبة الضريبة % (0 يعني بدون)', 'Tax rate % (0 for none)', 'tax_rate', { dir: 'ltr' })}
            {taxRateBad && (
              <p data-testid="tax-hint" className="text-xs text-amber-400 -mt-1">{ar ? 'نسبة الضريبة أرقام بس (مثال: 14). سيبها 0 لو مفيش ضريبة.' : 'Tax rate: digits only, like 14. Leave it 0 when there is no tax.'}</p>
            )}
            {field('ساعات العمل (اختياري، مثال: 9ص - 11م)', 'Working hours (optional)', 'working_hours')}
          </>)}
        </div>

        {error && <p className="mt-4 text-sm text-red-400 bg-red-950/40 border border-red-900 rounded-xl px-3 py-2">{error}</p>}

        <div className="flex items-center justify-between mt-6">
          <button
            type="button"
            onClick={() => setStep(step - 1)}
            disabled={step === 0 || loading}
            className="flex items-center gap-1 text-slate-400 hover:text-white disabled:opacity-0 px-3 py-2"
          >
            {ar ? <ArrowRight size={16} /> : <ArrowLeft size={16} />} {ar ? 'السابق' : 'Back'}
          </button>
          {step < 2 ? (
            <button
              type="button"
              onClick={() => stepValid && setStep(step + 1)}
              disabled={!stepValid}
              className="flex items-center gap-1 bg-teal-600 hover:bg-teal-500 disabled:opacity-40 text-white font-bold rounded-xl px-5 py-2.5"
            >
              {ar ? 'التالي' : 'Next'} {ar ? <ArrowLeft size={16} /> : <ArrowRight size={16} />}
            </button>
          ) : (
            <button
              type="button"
              onClick={submit}
              disabled={!stepValid || loading}
              className="flex items-center gap-2 bg-teal-600 hover:bg-teal-500 disabled:opacity-40 text-white font-bold rounded-xl px-5 py-2.5"
            >
              {loading && <Loader2 size={16} className="animate-spin" />}
              {ar ? 'ابدأ الشغل' : 'Finish & start'}
            </button>
          )}
        </div>
        </>)}
      </div>
    </div>
  );
};
