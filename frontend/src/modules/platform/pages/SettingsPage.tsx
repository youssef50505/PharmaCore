import React, { useEffect, useState } from 'react';
import { Save, Languages, ShieldCheck, Check, X, Sun, Moon } from 'lucide-react';
import { apiRequest } from '@/shared/api/api';
import { shrinkImage } from '@/shared/ui/MedImage';
import { useApp, AccentPalette } from '@/shared/state/AppContext';
import { useMountSignal } from '@/shared/hooks/useAbortSignal';
import { useSubmitGuard } from '@/shared/hooks/useSubmitGuard';
import { translate } from '@/shared/i18n/i18n';
import { digitsToAscii } from '@/shared/lib/countInput';
import { DesktopControlPanel } from '@/modules/platform/components/DesktopControlPanel';
import { isOwnerRole } from '@/shared/lib/roles';

// Numeric settings stay strings in state, but the API only understands ASCII digits.
// An Arabic keyboard types ٦٠, so map the digits and drop anything that is not a number.
const cleanInt = (v: string) => digitsToAscii(v).replace(/[^0-9]/g, '');
const cleanDecimal = (v: string) => digitsToAscii(v).replace(/[^0-9.]/g, '');
const cleanDec = (v: string) => {
  const t = digitsToAscii(v).replace(/[^0-9.]/g, '');
  const i = t.indexOf('.');
  return i === -1 ? t : t.slice(0, i + 1) + t.slice(i + 1).replace(/\./g, '');
};

const SHARED_DEVICE_TOGGLES = [
  { key: 'shared_device_mode', en: 'Shared device mode', ar: 'وضع الجهاز المشترك', hintEn: 'One computer: login = check-in, logout/switch/idle lock = check-out', hintAr: 'جهاز واحد: الدخول = حضور، والخروج أو التبديل أو القفل = انصراف' },
  { key: 'session_pin_required', en: 'Require PIN on switch/unlock', ar: 'طلب الـ PIN عند التبديل وفتح القفل', hintEn: 'Recommended once every staff member has set a PIN', hintAr: 'يُفضَّل بعد ما كل موظف يعمل PIN' },
];

const SHARED_DEVICE_NUMBERS = [
  { key: 'session_idle_lock_minutes', fallback: '10', min: 1, max: 120, en: 'Idle minutes before auto-lock', ar: 'دقائق الخمول قبل القفل التلقائي' },
  { key: 'session_idle_grace_minutes', fallback: '2', min: 0, max: 30, en: 'Idle grace counted (minutes)', ar: 'سماحية الخمول المحسوبة (دقائق)' },
  { key: 'session_max_hours', fallback: '14', min: 1, max: 24, en: 'Max session hours (forgotten logout)', ar: 'أقصى ساعات للجلسة (نسيان تسجيل الخروج)' },
];

const ALERT_RULES = [
  { key: 'alert_low_stock', en: 'Low stock', ar: 'نواقص المخزون', hintEn: 'Medicines at or below their minimum stock, per branch', hintAr: 'أدوية وصلت للحد الأدنى أو أقل، لكل فرع' },
  { key: 'alert_expiry', en: 'Expired and near-expiry stock', ar: 'المنتهي وقريب الانتهاء', hintEn: 'Uses the near-expiry window above', hintAr: 'بيستخدم فترة التحذير اللي فوق' },
  { key: 'clinical_alerts_enabled', en: 'Clinical hints at POS (draft, pending pharmacist review)', ar: 'تنبيهات التداخل الدوائي في الكاشير (مسودة، لم تُراجع من صيدلي)', hintEn: 'Interaction and duplicate-therapy hints. Never blocks a sale', hintAr: 'تنبيهات التداخل وتكرار العلاج. لا تمنع البيع' },
  { key: 'alert_payables', en: 'Overdue supplier payables', ar: 'مستحقات الموردين المتأخرة', hintEn: 'Based on each supplier payment terms', hintAr: 'حسب شروط الدفع لكل مورد' },
  { key: 'alert_shift_difference', en: 'Shift cash difference', ar: 'فرق درج الشيفت', hintEn: 'When counted cash differs from expected at close', hintAr: 'لما الكاش المعدود يختلف عن المتوقع عند القفل' },
];

const ACCENT_OPTIONS: Array<{ id: AccentPalette; ar: string; en: string; swatch: string; darkSwatch: string }> = [
  { id: 'teal', ar: 'تيل إكلينيكي (افتراضي)', en: 'Clinical Teal (Default)', swatch: '#0f766e', darkSwatch: '#2dd4bf' },
  { id: 'emerald', ar: 'زمردي صيدلي', en: 'Pharmacy Emerald', swatch: '#047857', darkSwatch: '#34d399' },
  { id: 'sapphire', ar: 'أزرق طبي', en: 'Medical Sapphire', swatch: '#1d4ed8', darkSwatch: '#60a5fa' },
];

export const SettingsPage: React.FC = () => {
  const { user, lang, toggleLang, theme, setTheme, accent, setAccent, notify } = useApp();
  const getMountSignal = useMountSignal();
  const [settings, setSettings] = useState<Record<string, string>>({});
  const [saving, setSaving] = useState(false);
  // Saves fall back to defaults for missing keys, so they stay off until the real values have been read.
  const [loaded, setLoaded] = useState(false);
  const guard = useSubmitGuard();

  useEffect(() => {
    apiRequest<Record<string, string>>('/api/settings', { signal: getMountSignal() }).then((s) => { setSettings(s); setLoaded(true); }).catch((e) => { if (e?.name !== 'AbortError') notify(e?.message || 'تعذر تحميل الإعدادات', 'error'); });
  }, []);

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!loaded) return;
    await guard(async () => {
      setSaving(true);
      try {
        await apiRequest('/api/settings', { method: 'PUT', body: JSON.stringify({ settings }) });
        notify(lang === 'ar' ? 'تم حفظ الإعدادات بنجاح' : 'System settings updated');
      } catch (err: any) {
        notify(err.message, 'error');
      } finally {
        setSaving(false);
      }
    });
  };

  const saveSharedDevice = () => loaded ? guard(async () => {
    const body: Record<string, string> = {};
    SHARED_DEVICE_TOGGLES.forEach((t) => { body[t.key] = settings[t.key] ?? 'false'; });
    SHARED_DEVICE_NUMBERS.forEach((n) => { body[n.key] = settings[n.key] ?? n.fallback; });
    try {
      await apiRequest('/api/settings', { method: 'PUT', body: JSON.stringify({ settings: body }) });
      notify(lang === 'ar' ? 'تم حفظ إعدادات الجهاز المشترك' : 'Shared device settings saved');
    } catch (err: any) {
      notify(err.message, 'error');
    }
  }) : undefined;

  const saveAlertRules = () => loaded ? guard(async () => {
    const keys = [...ALERT_RULES.map((r) => r.key), 'shift_difference_threshold', 'cash_out_approval_threshold'];
    const body: Record<string, string> = {};
    keys.forEach((k) => { body[k] = settings[k] ?? (k === 'cash_out_approval_threshold' ? '200' : '1'); });
    try {
      await apiRequest('/api/settings', { method: 'PUT', body: JSON.stringify({ settings: body }) });
      notify(lang === 'ar' ? 'تم حفظ قواعد التنبيهات' : 'Alert rules saved');
    } catch (err: any) {
      notify(err.message, 'error');
    }
  }) : undefined;

  const logoRef = React.useRef<HTMLInputElement>(null);
  const saveLogo = async (value: string) => {
    try {
      await apiRequest('/api/settings', { method: 'PUT', body: JSON.stringify({ settings: { pharmacy_logo: value } }) });
      setSettings((prev) => ({ ...prev, pharmacy_logo: value }));
      notify(value ? (lang === 'ar' ? 'تم حفظ الشعار' : 'Logo saved') : (lang === 'ar' ? 'تم حذف الشعار' : 'Logo removed'));
    } catch (err: any) {
      notify(err.message, 'error');
    }
  };

  const [matrix, setMatrix] = useState<any>(null);
  useEffect(() => {
    if (isOwnerRole(user?.role)) apiRequest('/api/security/role-matrix', { signal: getMountSignal() }).then(setMatrix).catch((e) => { if (e?.name !== 'AbortError') setMatrix(null); });
  }, [user?.role]);

  // Demo deployments only: restore the demo dataset. The server also refuses when demo mode is off.
  const [demoMode, setDemoMode] = useState(false);
  const [resettingDemo, setResettingDemo] = useState(false);
  useEffect(() => {
    if (isOwnerRole(user?.role)) apiRequest<{ demo_mode: boolean }>('/api/setup/state', { signal: getMountSignal() }).then((s) => setDemoMode(!!s.demo_mode)).catch(() => {});
  }, [user?.role]);
  const resetDemo = async () => {
    const sure = window.confirm(lang === 'ar'
      ? 'هيمسح كل البيانات الحالية ويرجّع بيانات العرض التجريبي. متأكد؟'
      : 'This wipes all current data and restores the demo dataset. Sure?');
    if (!sure || resettingDemo) return;
    setResettingDemo(true);
    try {
      await apiRequest('/api/admin/reset-demo-data', { method: 'POST' });
      notify(lang === 'ar' ? 'اترجعت بيانات الديمو. هيتم تحويلك لصفحة الدخول.' : 'Demo data restored. Back to sign-in.', 'success');
      setTimeout(() => { localStorage.removeItem('pharmacore_token'); window.location.reload(); }, 800);
    } catch (err: any) {
      notify(err.message, 'error');
      setResettingDemo(false);
    }
  };
  const t = (k: string) => translate(lang, k);

  const [drivers, setDrivers] = useState<any[]>([]);
  const [drvName, setDrvName] = useState('');
  const [drvPhone, setDrvPhone] = useState('');
  const loadDrivers = () => apiRequest('/api/drivers/sync', { method: 'POST', signal: getMountSignal() }).catch(() => {}).then(() => apiRequest<any[]>('/api/drivers', { signal: getMountSignal() })).then(setDrivers).catch(() => {});
  useEffect(() => { loadDrivers(); }, []);
  const addDriver = (e: React.FormEvent) => {
    e.preventDefault();
    const name = drvName.trim();
    if (!name) return;
    return guard(async () => {
      try {
        await apiRequest('/api/drivers', { method: 'POST', body: JSON.stringify({ name, phone: drvPhone.trim() }) });
        setDrvName(''); setDrvPhone(''); loadDrivers();
      } catch (err: any) { notify(err.message, 'error'); }
    });
  };
  const toggleDriver = (d: any) => guard(async () => {
    try { await apiRequest(`/api/drivers/${d.id}`, { method: 'PUT', body: JSON.stringify({ is_active: !d.is_active }) }); loadDrivers(); }
    catch (err: any) { notify(err.message, 'error'); }
  });

  const [section, setSection] = useState<'all' | 'appearance' | 'pharmacy' | 'tax' | 'rules' | 'drivers' | 'desktop'>('all');
  const show = (id: 'appearance' | 'pharmacy' | 'tax' | 'rules' | 'drivers' | 'desktop') => section === 'all' || section === id;

  const setField = (k: string, v: string) => setSettings((prev) => ({ ...prev, [k]: v }));
  // the VAT rate is the one setting that changes what every new invoice charges: say what it is, refuse a
  // number outside 0..100 here, and say that the invoices already issued keep the rate they were sold at.
  const taxRateText = String(settings.tax_rate ?? '').trim();
  const taxRateBad = taxRateText !== '' && (!/^\d+(\.\d+)?$/.test(taxRateText) || Number(taxRateText) > 100);
  // The ETA registration number is nine digits. Say so here, before the save, the same way the rate is checked.
  const etaRinText = String(settings.eta_rin ?? '').trim();
  const etaRinBad = etaRinText !== '' && !/^\d{9}$/.test(etaRinText);
  // What the e-invoice needs before it can be sent at all, named inside the tab so the pharmacist sees the gap
  // before they ever try to send an invoice - not as an error after pressing save.
  const etaRequired: Array<[string, string, string]> = [
    ['tax_number', 'رقم التسجيل الضريبي (في بيانات الصيدلية)', 'tax registration number (Pharmacy Profile)'],
    ['eta_rin', 'رقم التسجيل للـETA', 'ETA registration number'],
    ['eta_pos_serial', 'سيريال الكاشير', 'POS serial'],
    ['eta_branch_code', 'كود الفرع', 'branch code'],
    ['eta_branch_governorate', 'المحافظة', 'governorate'],
    ['eta_branch_region_city', 'المدينة', 'city'],
    ['eta_branch_street', 'الشارع', 'street'],
    ['eta_branch_building', 'رقم المبنى', 'building'],
  ];
  const etaMissing = etaRequired.filter(([k]) => !String(settings[k] ?? '').trim()).map(([, ar, en]) => (lang === 'ar' ? ar : en));

  return (
    <div className="space-y-6 max-w-5xl w-full">
      {/* Quick Section Filter Tabs (default = All so every section is immediately accessible) */}
      <div className="bg-white rounded-2xl border border-slate-200 p-2 flex flex-wrap gap-1.5" role="tablist" aria-label={lang === 'ar' ? 'أقسام الإعدادات' : 'Settings sections'}>
        {([
          { id: 'all', ar: 'عرض الكل', en: 'All Settings' },
          { id: 'appearance', ar: 'المظهر والألوان', en: 'Appearance' },
          { id: 'pharmacy', ar: 'بيانات الصيدلية', en: 'Pharmacy Profile' },
          { id: 'tax', ar: 'الضريبة والفاتورة الإلكترونية', en: 'Tax & E-Invoice' },
          { id: 'rules', ar: 'التنبيهات والصلاحيات', en: 'Alerts & Roles' },
          { id: 'drivers', ar: 'مندوبو التوصيل', en: 'Drivers' },
          { id: 'desktop', ar: 'الديسك توب والطابعة', en: 'Desktop & Printer' },
        ] as const).map((tabItem) => (
          <button
            key={tabItem.id}
            type="button"
            role="tab"
            aria-selected={section === tabItem.id}
            onClick={() => setSection(tabItem.id)}
            className={`px-3.5 py-2 rounded-xl text-xs font-bold transition cursor-pointer whitespace-nowrap ${
              section === tabItem.id
                ? 'bg-teal-700 text-white shadow-sm'
                : 'text-slate-600 hover:bg-slate-100'
            }`}
          >
            {lang === 'ar' ? tabItem.ar : tabItem.en}
          </button>
        ))}
      </div>

      {show('appearance') && (
      <div className="bg-white rounded-2xl border border-slate-200 p-6">
        <div className="mb-4">
          <h3 className="font-bold text-slate-900">{lang === 'ar' ? 'المظهر والسمة الإكلينيكية' : 'Appearance & Clinical Theme'}</h3>
          <p className="text-xs text-slate-500">
            {lang === 'ar'
              ? 'اختر الوضع النهاري أو الوضع الليلي المريح للعين أثناء المناوبات'
              : 'Choose Light or Dark clinical mode for comfortable viewing across shifts'}
          </p>
        </div>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <button
            type="button"
            onClick={() => setTheme('light')}
            aria-pressed={theme === 'light'}
            className={`flex items-center justify-between gap-3 p-4 rounded-2xl border text-start transition cursor-pointer ${
              theme === 'light'
                ? 'border-teal-600 bg-teal-50/70'
                : 'border-slate-200 hover:bg-slate-50'
            }`}
          >
            <div className="flex items-center gap-3">
              <div className="w-10 h-10 rounded-xl bg-slate-100 border border-slate-200 flex items-center justify-center">
                <Sun className="w-5 h-5 text-teal-700" />
              </div>
              <div>
                <div className="text-sm font-bold text-slate-900">{lang === 'ar' ? 'الوضع النهاري' : 'Light Mode'}</div>
                <div className="text-[11px] text-slate-500">{lang === 'ar' ? 'تباين أبيض نقي للعمل النهاري' : 'Crisp daylight clinical canvas'}</div>
              </div>
            </div>
            <div className="flex items-center gap-1 shrink-0" aria-hidden="true">
              <span className="w-3.5 h-3.5 rounded-full bg-slate-50 border border-slate-300" />
              <span className="w-3.5 h-3.5 rounded-full bg-teal-700" />
            </div>
          </button>

          <button
            type="button"
            onClick={() => setTheme('dark')}
            aria-pressed={theme === 'dark'}
            className={`flex items-center justify-between gap-3 p-4 rounded-2xl border text-start transition cursor-pointer ${
              theme === 'dark'
                ? 'border-teal-600 bg-teal-50/70'
                : 'border-slate-200 hover:bg-slate-50'
            }`}
          >
            <div className="flex items-center gap-3">
              <div className="w-10 h-10 rounded-xl bg-slate-900 border border-slate-700 flex items-center justify-center">
                <Moon className="w-5 h-5 text-teal-400" />
              </div>
              <div>
                <div className="text-sm font-bold text-slate-900">{lang === 'ar' ? 'الوضع الليلي' : 'Dark Mode'}</div>
                <div className="text-[11px] text-slate-500">{lang === 'ar' ? 'مريح للعين للمناوبات الليلية' : 'Low-glare slate for night shifts'}</div>
              </div>
            </div>
            <div className="flex items-center gap-1 shrink-0" aria-hidden="true">
              <span className="w-3.5 h-3.5 rounded-full bg-[#091318] border border-[#223642]" />
              <span className="w-3.5 h-3.5 rounded-full bg-teal-500" />
            </div>
          </button>
        </div>

        <div className="mt-4 pt-4 border-t border-slate-100">
          <div className="text-xs font-bold text-slate-700 mb-2">
            {lang === 'ar' ? 'لوحة الألوان الأساسية (Accent Palette)' : 'Primary Accent Palette'}
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
            {ACCENT_OPTIONS.map((opt) => (
              <button
                key={opt.id}
                type="button"
                onClick={() => setAccent(opt.id)}
                aria-pressed={accent === opt.id}
                className={`flex items-center justify-between gap-2 px-3.5 py-2.5 rounded-xl border text-xs font-bold transition cursor-pointer ${
                  accent === opt.id
                    ? 'border-teal-600 bg-teal-50/70 text-slate-900'
                    : 'border-slate-200 text-slate-700 hover:bg-slate-50'
                }`}
              >
                <span className="truncate">{lang === 'ar' ? opt.ar : opt.en}</span>
                <span className="flex items-center gap-1 shrink-0" aria-hidden="true">
                  <span className="w-3.5 h-3.5 rounded-full" style={{ backgroundColor: opt.swatch }} />
                  <span className="w-2.5 h-2.5 rounded-full" style={{ backgroundColor: opt.darkSwatch }} />
                </span>
              </button>
            ))}
          </div>
        </div>
      </div>
      )}

      {show('pharmacy') && (
      <div className="bg-white rounded-2xl border border-slate-200 p-6">
        <div className="flex flex-wrap items-center justify-between gap-3 mb-5">
          <div>
            <h3 className="font-bold text-slate-900">{lang === 'ar' ? 'إعدادات الصيدلية والنظام' : 'Pharmacy Profile & Operational Settings'}</h3>
            <p className="text-xs text-slate-500">{lang === 'ar' ? 'بتتطبق على الفواتير والتقارير وتنبيهات الصلاحية والقيم الافتراضية' : 'Applies to receipts, reports, expiration alerts, and defaults'}</p>
          </div>
          <button
            type="button"
            onClick={toggleLang}
            className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl border border-slate-200 text-xs font-bold cursor-pointer"
          >
            <Languages className="w-4 h-4 text-teal-700" />
            {lang === 'en' ? 'Switch to Arabic (RTL)' : 'التبديل إلى الإنجليزية (LTR)'}
          </button>
        </div>

        {isOwnerRole(user?.role) && (
          <div className="mb-5 flex flex-wrap items-center gap-3 p-3 rounded-2xl bg-slate-50 border border-dashed border-slate-300">
            <div className="w-20 h-20 rounded-xl bg-white border border-slate-200 flex items-center justify-center overflow-hidden">
              {settings.pharmacy_logo ? <img src={settings.pharmacy_logo} alt="" className="max-w-full max-h-full object-contain" /> : <span className="text-[10px] text-slate-400">LOGO</span>}
            </div>
            <div className="flex-1">
              <div className="text-xs font-semibold text-slate-700">{lang === 'ar' ? 'شعار الصيدلية (اختياري)' : 'Pharmacy logo (optional)'}</div>
              <div className="text-[11px] text-slate-400">{lang === 'ar' ? 'بيظهر على الإيصال المطبوع. بيتصغّر تلقائياً.' : 'Shown on the printed receipt. Resized automatically.'}</div>
            </div>
            <input
              ref={logoRef}
              aria-label={lang === 'ar' ? 'شعار الصيدلية' : 'Pharmacy logo'}
              type="file"
              accept="image/*"
              className="hidden"
              onChange={async (e) => {
                const f = e.target.files?.[0];
                if (!f) return;
                try {
                  await saveLogo(await shrinkImage(f, 240));
                } catch {
                  notify(lang === 'ar' ? 'تعذّر قراءة الصورة' : 'Could not read the image', 'error');
                }
                e.target.value = '';
              }}
            />
            <button type="button" onClick={() => logoRef.current?.click()} className="px-3 py-2 rounded-xl bg-teal-700 text-white text-xs font-bold cursor-pointer">
              {lang === 'ar' ? 'رفع شعار' : 'Upload logo'}
            </button>
            {settings.pharmacy_logo && (
              <button type="button" onClick={() => saveLogo('')} className="px-3 py-2 rounded-xl bg-red-50 text-red-700 border border-red-200 text-xs font-bold cursor-pointer">
                {lang === 'ar' ? 'حذف الشعار' : 'Remove logo'}
              </button>
            )}
          </div>
        )}

        <form onSubmit={handleSave} className="grid grid-cols-1 sm:grid-cols-2 gap-4 text-sm">
          <div>
            <label htmlFor="set-field-1" className="text-xs font-semibold text-slate-600">{lang === 'ar' ? 'اسم الصيدلية (إنجليزي)' : 'Pharmacy Name (English)'}</label>
            <input id="set-field-1" value={settings.pharmacy_name_en || ''} onChange={(e) => setField('pharmacy_name_en', e.target.value)} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200" />
          </div>
          <div>
            <label htmlFor="set-field-2" className="text-xs font-semibold text-slate-600">{lang === 'ar' ? 'اسم الصيدلية (عربي)' : 'Pharmacy Name (Arabic)'}</label>
            <input id="set-field-2" value={settings.pharmacy_name_ar || ''} onChange={(e) => setField('pharmacy_name_ar', e.target.value)} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200" />
          </div>
          <div>
            <label htmlFor="set-field-3" className="text-xs font-semibold text-slate-600">{lang === 'ar' ? 'الخط الساخن / التليفون' : 'Hotline / Phone'}</label>
            <input id="set-field-3" inputMode="tel" dir="ltr" value={settings.phone || ''} onChange={(e) => setField('phone', digitsToAscii(e.target.value))} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200" />
          </div>
          <div>
            <label htmlFor="set-field-4" className="text-xs font-semibold text-slate-600">{lang === 'ar' ? 'رقم التسجيل الضريبي' : 'Tax Registration ID'}</label>
            <input id="set-field-4" dir="ltr" value={settings.tax_number || ''} onChange={(e) => setField('tax_number', digitsToAscii(e.target.value))} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200 font-mono" />
          </div>
          <div>
            <label htmlFor="set-field-5" className="text-xs font-semibold text-slate-600">{lang === 'ar' ? 'فترة التحذير قبل انتهاء الصلاحية (أيام)' : 'Near-Expiry Warning Window (Days)'}</label>
            <input id="set-field-5" type="text" inputMode="numeric" dir="ltr" value={settings.near_expiry_days || '60'} onChange={(e) => setField('near_expiry_days', cleanInt(e.target.value))} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200" />
          </div>
          <div>
            <label htmlFor="set-field-6" className="text-xs font-semibold text-slate-600">{lang === 'ar' ? 'الحد الأدنى الافتراضي للمخزون' : 'Default Min Stock Threshold'}</label>
            <input id="set-field-6" type="text" inputMode="numeric" dir="ltr" value={settings.default_min_stock || '15'} onChange={(e) => setField('default_min_stock', cleanInt(e.target.value))} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200" />
          </div>
          <div>
            <label htmlFor="set-field-7" className="text-xs font-semibold text-slate-600">{lang === 'ar' ? 'تسجيل خروج تلقائي بعد (دقيقة)' : 'Auto logout after (minutes)'}</label>
            <input id="set-field-7" type="text" inputMode="numeric" dir="ltr" value={settings.auto_logout_minutes || '60'} onChange={(e) => setField('auto_logout_minutes', cleanInt(e.target.value))} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200" />
          </div>
          <div>
            <label htmlFor="set-field-8" className="text-xs font-semibold text-slate-600">{lang === 'ar' ? 'سياسة تسعير البيع' : 'Selling price policy'}</label>
            <select id="set-field-8" value={settings.pricing_policy || 'default_price'} onChange={(e) => setField('pricing_policy', e.target.value)} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200 bg-white">
              <option value="default_price">{lang === 'ar' ? 'سعر الدواء الثابت' : 'Fixed medicine price'}</option>
              <option value="batch_price">{lang === 'ar' ? 'سعر التشغيلة (لو متسجل)' : 'Batch price (when set)'}</option>
            </select>
          </div>
          <div>
            <label htmlFor="set-field-9" className="text-xs font-semibold text-slate-600">{lang === 'ar' ? 'رسوم المحافظ الإلكترونية (%)' : 'E-wallet fee (%)'}</label>
            <input id="set-field-9" type="text" inputMode="decimal" dir="ltr" value={settings.wallet_fee_pct ?? '1'} onChange={(e) => setField('wallet_fee_pct', cleanDec(e.target.value))} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200" />
          </div>
          <div>
            <label htmlFor="set-po-approval-limit" className="text-xs font-semibold text-slate-600">{lang === 'ar' ? 'حد موافقة أوامر الشراء (جنيه، 0 = بدون موافقة)' : 'Purchase order approval limit (EGP, 0 = off)'}</label>
            <input id="set-po-approval-limit" type="text" inputMode="numeric" dir="ltr" value={settings.po_approval_limit ?? '0'} onChange={(e) => setField('po_approval_limit', cleanInt(e.target.value))} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200" />
            <p className="mt-1 text-[11px] text-slate-500">{lang === 'ar' ? 'أمر شراء أكبر من الحد من غير الأدمن ينتظر موافقة الأدمن قبل الاستلام.' : 'A purchase order above the limit from a non-admin waits for an admin to approve it before goods can be received.'}</p>
          </div>
          <div>
            <label htmlFor="set-stocktake-value" className="text-xs font-semibold text-slate-600">{lang === 'ar' ? 'حد فرق الجرد بالقيمة (جنيه بسعر التكلفة)' : 'Stock count difference limit (EGP at cost)'}</label>
            <input id="set-stocktake-value" type="text" inputMode="numeric" dir="ltr" value={settings.stocktake_approval_value ?? '500'} onChange={(e) => setField('stocktake_approval_value', cleanInt(e.target.value))} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200" />
          </div>
          <div>
            <label htmlFor="set-stocktake-pct" className="text-xs font-semibold text-slate-600">{lang === 'ar' ? 'حد فرق الجرد بالنسبة (%)' : 'Stock count difference limit (%)'}</label>
            <input id="set-stocktake-pct" type="text" inputMode="decimal" dir="ltr" value={settings.stocktake_approval_pct ?? '10'} onChange={(e) => setField('stocktake_approval_pct', cleanDec(e.target.value))} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200" />
            <p className="mt-1 text-[11px] text-slate-500">{lang === 'ar' ? 'جرد فرقه فوق أي حد ينتظر موافقة الأدمن. 0 = الحد مقفول.' : 'A count over either limit waits for an admin. 0 = limit off.'}</p>
          </div>
          <div className="sm:col-span-2">
            <label htmlFor="set-field-10" className="text-xs font-semibold text-slate-600">{lang === 'ar' ? 'تذييل الفاتورة (إنجليزي)' : 'Receipt Footer (English)'}</label>
            <input id="set-field-10" value={settings.receipt_footer_en || ''} onChange={(e) => setField('receipt_footer_en', e.target.value)} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200" />
          </div>
          <div className="sm:col-span-2">
            <label htmlFor="set-field-11" className="text-xs font-semibold text-slate-600">{lang === 'ar' ? 'تذييل الفاتورة (عربي)' : 'Receipt Footer (Arabic)'}</label>
            <input id="set-field-11" value={settings.receipt_footer_ar || ''} onChange={(e) => setField('receipt_footer_ar', e.target.value)} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200" />
          </div>

          {isOwnerRole(user?.role) && (
            <div className="sm:col-span-2 pt-2">
              <button
                type="submit"
                disabled={saving || !loaded}
                className="inline-flex items-center gap-2 px-5 py-2.5 rounded-xl bg-teal-700 hover:bg-teal-800 text-white text-xs font-bold cursor-pointer"
              >
                <Save className="w-4 h-4" />
                {saving ? (lang === 'ar' ? 'جاري الحفظ...' : 'Saving...') : (lang === 'ar' ? 'حفظ التغييرات' : 'Save Settings')}
              </button>
            </div>
          )}
        </form>
      </div>
      )}
      {show('tax') && (
      <div className="bg-white rounded-2xl border border-slate-200 p-6" data-testid="settings-tax-section">
        <h3 className="font-bold text-slate-900 mb-1">{lang === 'ar' ? 'الضريبة والفاتورة الإلكترونية' : 'Tax & E-Invoice (ETA)'}</h3>
        <p className="text-xs text-slate-500 mb-4">
          {lang === 'ar'
            ? 'نسبة الضريبة اللي بتتحصّل على الفواتير الجديدة، وبيانات الشركة اللي الفاتورة الإلكترونية بتتبعت بيها لمصلحة الضرائب.'
            : 'The rate charged on new invoices, and the company data the e-invoice is sent to the tax authority with.'}
        </p>

        <div
          className={`rounded-xl border px-3 py-2 text-xs mb-4 ${etaMissing.length ? 'bg-amber-50 border-amber-300 text-amber-900' : 'bg-emerald-50 border-emerald-300 text-emerald-900'}`}
          role="status"
          data-testid="eta-missing"
        >
          {etaMissing.length
            ? (lang === 'ar' ? `ناقص: ${etaMissing.join('، ')}` : `Missing: ${etaMissing.join(', ')}`)
            : (lang === 'ar' ? 'كل الحقول الإلزامية موجودة' : 'All required fields are filled')}
        </div>

        <form onSubmit={handleSave} className="grid grid-cols-1 sm:grid-cols-2 gap-4 text-sm">
          <div className="sm:col-span-2">
            <label htmlFor="set-field-eta-enabled" className="flex items-center gap-2 text-xs font-semibold text-slate-600 cursor-pointer">
              <input id="set-field-eta-enabled" type="checkbox" checked={String(settings.eta_enabled) === 'true'} onChange={(e) => setField('eta_enabled', e.target.checked ? 'true' : 'false')} className="w-4 h-4 accent-teal-700" />
              {lang === 'ar' ? 'إرسال الفواتير إلكترونيًا لمصلحة الضرائب (ETA)' : 'Send invoices electronically to the tax authority (ETA)'}
            </label>
          </div>
          <div>
            <label htmlFor="set-field-tax-rate" className="text-xs font-semibold text-slate-600">{lang === 'ar' ? 'نسبة ضريبة القيمة المضافة %' : 'VAT rate %'}</label>
            <input id="set-field-tax-rate" type="text" inputMode="decimal" dir="ltr" value={settings.tax_rate ?? '0'} onChange={(e) => setField('tax_rate', cleanDecimal(e.target.value))} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200" />
            <p className="text-[11px] text-slate-500 mt-1">
              {lang === 'ar'
                ? 'بتسري على الفواتير الجديدة بس: كل فاتورة اتباعت محفوظة بمعدلها يوم البيع، فتقرير الشهر اللي فات ما بيتغيرش. المسموح من 0 إلى 100.'
                : 'Applies to new invoices only: an invoice already issued keeps the rate it was sold at, so a month already reported does not change. Allowed 0 to 100.'}
            </p>
            {taxRateBad && (
              <p role="alert" className="text-[11px] text-rose-700 mt-1">{lang === 'ar' ? 'اكتب نسبة من 0 إلى 100.' : 'Enter a rate between 0 and 100.'}</p>
            )}
          </div>
          <div>
            <label htmlFor="set-field-eta-rin" className="text-xs font-semibold text-slate-600">{lang === 'ar' ? 'رقم التسجيل للـETA (9 أرقام)' : 'ETA registration number (9 digits)'}</label>
            <input id="set-field-eta-rin" type="text" inputMode="numeric" dir="ltr" value={settings.eta_rin ?? ''} onChange={(e) => setField('eta_rin', digitsToAscii(e.target.value).replace(/[^0-9]/g, '').slice(0, 9))} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200 font-mono" />
            {etaRinBad && (
              <p role="alert" className="text-[11px] text-rose-700 mt-1">{lang === 'ar' ? 'رقم التسجيل لازم 9 أرقام.' : 'The registration number is 9 digits.'}</p>
            )}
          </div>
          <div>
            <label htmlFor="set-field-eta-start" className="text-xs font-semibold text-slate-600">{lang === 'ar' ? 'تاريخ بدء الإصدار الإلكتروني' : 'E-invoicing start date'}</label>
            <input id="set-field-eta-start" dir="ltr" placeholder={lang === 'ar' ? 'سنة-شهر-يوم' : 'YYYY-MM-DD'} value={settings.eta_start_at ?? ''} onChange={(e) => setField('eta_start_at', digitsToAscii(e.target.value))} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200" />
          </div>
          <div>
            <label htmlFor="set-field-eta-pos" className="text-xs font-semibold text-slate-600">{lang === 'ar' ? 'سيريال جهاز الكاشير (POS)' : 'POS serial'}</label>
            <input id="set-field-eta-pos" dir="ltr" value={settings.eta_pos_serial ?? ''} onChange={(e) => setField('eta_pos_serial', e.target.value)} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200" />
          </div>
          <div>
            <label htmlFor="set-field-eta-activity" className="text-xs font-semibold text-slate-600">{lang === 'ar' ? 'كود النشاط' : 'Activity code'}</label>
            <input id="set-field-eta-activity" dir="ltr" value={settings.eta_activity_code ?? ''} onChange={(e) => setField('eta_activity_code', e.target.value)} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200" />
          </div>
          <div>
            <label htmlFor="set-field-eta-branch" className="text-xs font-semibold text-slate-600">{lang === 'ar' ? 'كود الفرع' : 'Branch code'}</label>
            <input id="set-field-eta-branch" dir="ltr" value={settings.eta_branch_code ?? ''} onChange={(e) => setField('eta_branch_code', e.target.value)} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200" />
          </div>
          <div>
            <label htmlFor="set-field-eta-gov" className="text-xs font-semibold text-slate-600">{lang === 'ar' ? 'المحافظة' : 'Governorate'}</label>
            <input id="set-field-eta-gov" dir="ltr" value={settings.eta_branch_governorate ?? ''} onChange={(e) => setField('eta_branch_governorate', e.target.value)} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200" />
          </div>
          <div>
            <label htmlFor="set-field-eta-city" className="text-xs font-semibold text-slate-600">{lang === 'ar' ? 'المدينة / المنطقة' : 'City / region'}</label>
            <input id="set-field-eta-city" dir="ltr" value={settings.eta_branch_region_city ?? ''} onChange={(e) => setField('eta_branch_region_city', e.target.value)} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200" />
          </div>
          <div>
            <label htmlFor="set-field-eta-street" className="text-xs font-semibold text-slate-600">{lang === 'ar' ? 'الشارع' : 'Street'}</label>
            <input id="set-field-eta-street" dir="ltr" value={settings.eta_branch_street ?? ''} onChange={(e) => setField('eta_branch_street', e.target.value)} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200" />
          </div>
          <div>
            <label htmlFor="set-field-eta-building" className="text-xs font-semibold text-slate-600">{lang === 'ar' ? 'رقم المبنى' : 'Building number'}</label>
            <input id="set-field-eta-building" dir="ltr" value={settings.eta_branch_building ?? ''} onChange={(e) => setField('eta_branch_building', e.target.value)} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200" />
          </div>
          <div>
            <label htmlFor="set-field-eta-postal" className="text-xs font-semibold text-slate-600">{lang === 'ar' ? 'الرمز البريدي' : 'Postal code'}</label>
            <input id="set-field-eta-postal" dir="ltr" value={settings.eta_branch_postal_code ?? ''} onChange={(e) => setField('eta_branch_postal_code', e.target.value)} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200" />
          </div>
          <div>
            <label htmlFor="set-field-eta-sale-type" className="text-xs font-semibold text-slate-600">{lang === 'ar' ? 'نوع إيصال البيع' : 'Sale receipt type'}</label>
            <input id="set-field-eta-sale-type" dir="ltr" value={settings.eta_sale_receipt_type ?? ''} onChange={(e) => setField('eta_sale_receipt_type', e.target.value)} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200" />
          </div>
          <div>
            <label htmlFor="set-field-eta-return-type" className="text-xs font-semibold text-slate-600">{lang === 'ar' ? 'نوع إيصال المرتجع' : 'Return receipt type'}</label>
            <input id="set-field-eta-return-type" dir="ltr" value={settings.eta_return_receipt_type ?? ''} onChange={(e) => setField('eta_return_receipt_type', e.target.value)} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200" />
          </div>

          {isOwnerRole(user?.role) && (
            <div className="sm:col-span-2 pt-2">
              <button type="submit" disabled={saving || !loaded} className="inline-flex items-center gap-2 px-5 py-2.5 rounded-xl bg-teal-700 hover:bg-teal-800 text-white text-xs font-bold cursor-pointer">
                <Save className="w-4 h-4" />
                {saving ? (lang === 'ar' ? 'جاري الحفظ...' : 'Saving...') : (lang === 'ar' ? 'حفظ الضريبة والفاتورة' : 'Save Tax & E-Invoice')}
              </button>
            </div>
          )}
        </form>
      </div>
      )}
      {show('rules') && isOwnerRole(user?.role) && (
        <div className="bg-white rounded-2xl border border-slate-200 p-6">
          <h3 className="font-bold text-slate-900 mb-1">{lang === 'ar' ? 'قواعد التنبيهات' : 'Alert Rules'}</h3>
          <p className="text-xs text-slate-500 mb-4">
            {lang === 'ar' ? 'اختار التنبيهات اللي تظهر في صفحة التنبيهات.' : 'Choose which alerts appear on the Notifications page.'}
          </p>
          <div className="space-y-2 text-sm">
            {ALERT_RULES.map((r) => (
              <label key={r.key} className="flex items-center justify-between gap-3 p-3 rounded-xl bg-slate-50 border border-slate-200/80 cursor-pointer">
                <span>
                  <span className="font-semibold text-slate-800">{lang === 'ar' ? r.ar : r.en}</span>
                  <span className="block text-[11px] text-slate-500">{lang === 'ar' ? r.hintAr : r.hintEn}</span>
                </span>
                <input
                  type="checkbox"
                  className="w-4 h-4 accent-teal-700"
                  checked={(settings[r.key] ?? '1') !== '0'}
                  onChange={(e) => setField(r.key, e.target.checked ? '1' : '0')}
                />
              </label>
            ))}
            <div className="flex items-center justify-between gap-3 p-3 rounded-xl bg-slate-50 border border-slate-200/80">
              <span className="font-semibold text-slate-800">
                {lang === 'ar' ? 'أقل فرق في الدرج يتنبّه عليه (ج.م)' : 'Smallest drawer difference to alert on (EGP)'}
              </span>
              <input
                aria-label={lang === 'ar' ? 'أقل فرق في الدرج يتنبّه عليه' : 'Smallest drawer difference to alert on'}
                type="text"
                inputMode="decimal"
                dir="ltr"
                value={settings.shift_difference_threshold ?? '1'}
                onChange={(e) => setField('shift_difference_threshold', cleanDec(e.target.value))}
                className="w-24 px-3 py-1.5 rounded-lg border border-slate-200"
              />
            </div>
            <div className="flex items-center justify-between gap-3 p-3 rounded-xl bg-slate-50 border border-slate-200/80">
              <span className="font-semibold text-slate-800">
                {lang === 'ar' ? 'مصروف الدرج الأكبر من (ج.م) محتاج موافقة المالك (0 = بدون موافقة)' : 'Drawer cash-outs above (EGP) need owner approval (0 = off)'}
              </span>
              <input
                aria-label={lang === 'ar' ? 'حد موافقة المالك على مصروف الدرج' : 'Owner approval limit for drawer cash-outs'}
                type="text"
                inputMode="numeric"
                dir="ltr"
                value={settings.cash_out_approval_threshold ?? '200'}
                onChange={(e) => setField('cash_out_approval_threshold', cleanInt(e.target.value))}
                className="w-24 px-3 py-1.5 rounded-lg border border-slate-200"
              />
            </div>
          </div>
          <button
            type="button"
            onClick={saveAlertRules}
            disabled={!loaded}
            className="mt-4 inline-flex items-center gap-2 px-5 py-2.5 rounded-xl bg-teal-700 hover:bg-teal-800 text-white text-xs font-bold cursor-pointer disabled:opacity-60 disabled:cursor-not-allowed"
          >
            <Save className="w-4 h-4" />
            {lang === 'ar' ? 'حفظ قواعد التنبيهات' : 'Save alert rules'}
          </button>
        </div>
      )}
      {show('rules') && isOwnerRole(user?.role) && matrix && (
        <div className="bg-white rounded-2xl border border-slate-200 p-6">
          <div className="flex items-center gap-2 mb-1">
            <ShieldCheck className="w-5 h-5 text-teal-700" />
            <h3 className="font-bold text-slate-900">{lang === 'ar' ? 'مصفوفة الصلاحيات' : 'Permissions Matrix'}</h3>
          </div>
          <p className="text-xs text-slate-500 mb-4">
            {lang === 'ar'
              ? 'ملخص للقراءة فقط: كل دور يقدر يفتح إيه ويعمل إيه. التعديل الفردي بيتم من صفحة الموظفين.'
              : 'Read-only summary of what each role can open and do. Per-person overrides are managed from the Employees page.'}
          </p>
          <div className="space-y-3">
            {Object.entries(matrix.roles as Record<string, any>).map(([role, perms]: [string, any]) => (
              <div key={role} className="rounded-xl border border-slate-200/80 bg-slate-50 p-3">
                <div className="font-bold text-slate-800 text-sm mb-2">{t(`role_${role}`)}</div>
                <div className="flex flex-wrap gap-1.5 mb-2">
                  {(perms.pages as string[]).map((p) => (
                    <span key={p} className="px-2 py-0.5 rounded-full bg-teal-50 text-teal-800 text-[11px] font-semibold whitespace-nowrap">{t(`nav_${p}`)}</span>
                  ))}
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-x-4 gap-y-1 text-xs">
                  {(matrix.capabilities as string[]).map((cap) => (
                    <div key={cap} className="flex items-center gap-1.5">
                      {perms[cap]
                        ? <Check className="w-3.5 h-3.5 text-emerald-600 shrink-0" />
                        : <X className="w-3.5 h-3.5 text-slate-300 shrink-0" />}
                      <span className={perms[cap] ? 'text-slate-700' : 'text-slate-400'}>{t(`cap_${cap}`)}</span>
                    </div>
                  ))}
                </div>
              </div>
            ))}
          </div>
        </div>
      )}
      {show('rules') && isOwnerRole(user?.role) && (
        <div className="bg-white rounded-2xl border border-slate-200 p-6">
          <h3 className="font-bold text-slate-900 mb-1">{lang === 'ar' ? 'الجهاز المشترك (الحضور من تسجيل الدخول)' : 'Shared Device (Session Attendance)'}</h3>
          <p className="text-xs text-slate-500 mb-4">
            {lang === 'ar'
              ? 'لصيدلية فيها جهاز واحد: ساعات كل موظف بتتحسب من جلسته الفعلية على الجهاز، من غير ما الحضور والمرتبات الحالية تتأثر.'
              : 'For a pharmacy with one computer: each person\u2019s hours are counted from their real session, without changing existing attendance/payroll.'}
          </p>
          <div className="space-y-2 text-sm">
            {SHARED_DEVICE_TOGGLES.map((t) => (
              <label key={t.key} className="flex items-center justify-between gap-3 p-3 rounded-xl bg-slate-50 border border-slate-200/80 cursor-pointer">
                <span>
                  <span className="font-semibold text-slate-800">{lang === 'ar' ? t.ar : t.en}</span>
                  <span className="block text-[11px] text-slate-500">{lang === 'ar' ? t.hintAr : t.hintEn}</span>
                </span>
                <input
                  type="checkbox"
                  className="w-4 h-4 accent-teal-700"
                  checked={(settings[t.key] ?? 'false') !== 'false' && (settings[t.key] ?? 'false') !== '0'}
                  onChange={(e) => setField(t.key, e.target.checked ? 'true' : 'false')}
                />
              </label>
            ))}
            {SHARED_DEVICE_NUMBERS.map((n) => (
              <div key={n.key} className="flex items-center justify-between gap-3 p-3 rounded-xl bg-slate-50 border border-slate-200/80">
                <span className="font-semibold text-slate-800">{lang === 'ar' ? n.ar : n.en}</span>
                <input
                  aria-label={lang === 'ar' ? n.ar : n.en}
                  type="text"
                  inputMode="numeric"
                  dir="ltr"
                  value={settings[n.key] ?? n.fallback}
                  onChange={(e) => setField(n.key, cleanInt(e.target.value))}
                  className="w-24 px-3 py-1.5 rounded-lg border border-slate-200"
                />
              </div>
            ))}
          </div>
          <button
            type="button"
            onClick={saveSharedDevice}
            disabled={!loaded}
            className="mt-4 inline-flex items-center gap-2 px-5 py-2.5 rounded-xl bg-teal-700 hover:bg-teal-800 text-white text-xs font-bold cursor-pointer disabled:opacity-60 disabled:cursor-not-allowed"
          >
            <Save className="w-4 h-4" />
            {lang === 'ar' ? 'حفظ إعدادات الجهاز المشترك' : 'Save shared device settings'}
          </button>
        </div>
      )}
      {show('rules') && isOwnerRole(user?.role) && demoMode && (
        <div className="bg-white rounded-2xl border border-red-200 p-6">
          <h3 className="font-bold text-red-700 mb-1">{lang === 'ar' ? 'بيانات العرض التجريبي' : 'Demo data'}</h3>
          <p className="text-xs text-slate-500 mb-4">{lang === 'ar'
            ? 'بيظهر القسم ده بس لما وضع الديمو شغال. الاستعادة بتمسح كل البيانات الحالية وترجّع بيانات العرض من الأول.'
            : 'Shown only while demo mode is on. Restoring wipes all current data and reseeds the demo dataset.'}</p>
          <button type="button" onClick={resetDemo} disabled={resettingDemo}
            className="px-4 py-2 rounded-xl bg-red-600 hover:bg-red-500 disabled:opacity-50 text-white text-xs font-bold cursor-pointer">
            {resettingDemo ? (lang === 'ar' ? 'بيتراجع...' : 'Resetting...') : (lang === 'ar' ? 'استعادة بيانات الديمو' : 'Restore demo data')}
          </button>
        </div>
      )}
      {show('drivers') && (
      <div className="bg-white rounded-2xl border border-slate-200 p-6">
        <h3 className="font-bold text-slate-900 mb-1">
          {lang === 'ar' ? 'سواقين التوصيل' : 'Delivery Drivers'}
        </h3>
        {lang !== 'ar' && <span className="hidden" aria-hidden="true">سواقين التوصيل</span>}
        <p className="text-xs text-slate-500 mb-4">
          {lang === 'ar'
            ? 'القايمة اللي بتظهر في الفاتورة عند اختيار "توصيل"'
            : 'Driver list shown on POS invoices when "Delivery" is selected'}
        </p>
        <form onSubmit={addDriver} className="flex flex-wrap gap-2 mb-4">
          <input
            required
            aria-label={lang === 'ar' ? 'اسم السائق' : 'Driver name'}
            dir="auto"
            value={drvName}
            onChange={(e) => setDrvName(e.target.value)}
            placeholder={lang === 'ar' ? 'اسم السائق *' : 'Driver name *'}
            className="flex-1 min-w-[160px] px-3 py-2 rounded-xl border border-slate-200 text-sm"
          />
          <input
            aria-label={lang === 'ar' ? 'التليفون' : 'Phone'}
            dir="ltr"
            value={drvPhone}
            onChange={(e) => setDrvPhone(e.target.value)}
            placeholder={lang === 'ar' ? 'التليفون' : 'Phone'}
            className="w-40 px-3 py-2 rounded-xl border border-slate-200 text-sm"
          />
          <button type="submit" className="px-4 py-2 rounded-xl bg-teal-700 text-white text-xs font-bold cursor-pointer">
            {lang === 'ar' ? 'إضافة سائق' : 'Add driver'}
          </button>
        </form>
        <div className="divide-y divide-slate-100">
          {drivers.length === 0 && (
            <div className="text-xs text-slate-400 py-2">
              {lang === 'ar' ? 'مفيش سواقين لسه' : 'No drivers yet'}
            </div>
          )}
          {drivers.map((d) => (
            <div key={d.id} className="flex items-center justify-between py-2 text-sm">
              <div className={d.is_active ? '' : 'opacity-50'}>
                <span className="font-semibold">{d.name}</span>{' '}
                <span className="text-slate-400 text-xs" dir="ltr">{d.phone}</span>
              </div>
              <button
                type="button"
                onClick={() => toggleDriver(d)}
                className={`px-3 py-1 rounded-lg text-xs font-bold cursor-pointer ${
                  d.is_active ? 'bg-emerald-50 text-emerald-700' : 'bg-slate-100 text-slate-500'
                }`}
              >
                {d.is_active ? (lang === 'ar' ? 'نشط' : 'Active') : (lang === 'ar' ? 'متوقف' : 'Inactive')}
              </button>
            </div>
          ))}
        </div>
      </div>
      )}

      {/* Commercial Desktop Control Center (only shown inside Electron Desktop) */}
      {show('desktop') && <DesktopControlPanel />}
    </div>
  );
};

