import React, { useEffect, useState } from 'react';
import { Save, Languages, Sparkles } from 'lucide-react';
import { apiRequest } from '../api';
import { shrinkImage } from '../components/MedImage';
import { useApp } from '../context/AppContext';

export const SettingsPage: React.FC = () => {
  const { user, lang, toggleLang, notify } = useApp();
  const [settings, setSettings] = useState<Record<string, string>>({});
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    apiRequest<Record<string, string>>('/api/settings').then(setSettings);
  }, []);

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    try {
      await apiRequest('/api/settings', { method: 'PUT', body: JSON.stringify({ settings }) });
      notify(lang === 'ar' ? 'تم حفظ الإعدادات بنجاح' : 'System settings updated');
    } catch (err: any) {
      notify(err.message, 'error');
    } finally {
      setSaving(false);
    }
  };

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

  const setField = (k: string, v: string) => setSettings((prev) => ({ ...prev, [k]: v }));

  return (
    <div className="space-y-6 max-w-3xl">
      <div className="bg-white rounded-2xl border border-slate-200 p-6">
        <div className="flex items-center justify-between mb-5">
          <div>
            <h3 className="font-bold text-slate-900">{lang === 'ar' ? 'إعدادات الصيدلية والنظام' : 'Pharmacy Profile & Operational Settings'}</h3>
            <p className="text-xs text-slate-500">Applies to receipts, reports, expiration alerts, and defaults</p>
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

        {user?.role === 'admin' && (
          <div className="mb-5 flex items-center gap-3 p-3 rounded-2xl bg-slate-50 border border-dashed border-slate-300">
            <div className="w-20 h-20 rounded-xl bg-white border border-slate-200 flex items-center justify-center overflow-hidden">
              {settings.pharmacy_logo ? <img src={settings.pharmacy_logo} alt="" className="max-w-full max-h-full object-contain" /> : <span className="text-[10px] text-slate-400">LOGO</span>}
            </div>
            <div className="flex-1">
              <div className="text-xs font-semibold text-slate-700">{lang === 'ar' ? 'شعار الصيدلية (اختياري)' : 'Pharmacy logo (optional)'}</div>
              <div className="text-[11px] text-slate-400">{lang === 'ar' ? 'بيظهر على الإيصال المطبوع. بيتصغّر تلقائياً.' : 'Shown on the printed receipt. Resized automatically.'}</div>
            </div>
            <input
              ref={logoRef}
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
            <label className="text-xs font-semibold text-slate-600">Pharmacy Name (English)</label>
            <input value={settings.pharmacy_name_en || ''} onChange={(e) => setField('pharmacy_name_en', e.target.value)} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200" />
          </div>
          <div>
            <label className="text-xs font-semibold text-slate-600">اسم الصيدلية (العربية)</label>
            <input value={settings.pharmacy_name_ar || ''} onChange={(e) => setField('pharmacy_name_ar', e.target.value)} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200" />
          </div>
          <div>
            <label className="text-xs font-semibold text-slate-600">Hotline / Phone</label>
            <input value={settings.phone || ''} onChange={(e) => setField('phone', e.target.value)} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200" />
          </div>
          <div>
            <label className="text-xs font-semibold text-slate-600">Tax Registration ID</label>
            <input value={settings.tax_number || ''} onChange={(e) => setField('tax_number', e.target.value)} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200 font-mono" />
          </div>
          <div>
            <label className="text-xs font-semibold text-slate-600">Near-Expiry Warning Window (Days)</label>
            <input type="number" value={settings.near_expiry_days || '60'} onChange={(e) => setField('near_expiry_days', e.target.value)} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200" />
          </div>
          <div>
            <label className="text-xs font-semibold text-slate-600">Default Min Stock Threshold</label>
            <input type="number" value={settings.default_min_stock || '15'} onChange={(e) => setField('default_min_stock', e.target.value)} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200" />
          </div>
          <div className="sm:col-span-2">
            <label className="text-xs font-semibold text-slate-600">Receipt Footer (English)</label>
            <input value={settings.receipt_footer_en || ''} onChange={(e) => setField('receipt_footer_en', e.target.value)} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200" />
          </div>
          <div className="sm:col-span-2">
            <label className="text-xs font-semibold text-slate-600">تذييل الفاتورة (العربية)</label>
            <input value={settings.receipt_footer_ar || ''} onChange={(e) => setField('receipt_footer_ar', e.target.value)} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200" />
          </div>

          {user?.role === 'admin' && (
            <div className="sm:col-span-2 pt-2">
              <button
                type="submit"
                disabled={saving}
                className="inline-flex items-center gap-2 px-5 py-2.5 rounded-xl bg-teal-700 hover:bg-teal-800 text-white text-xs font-bold cursor-pointer"
              >
                <Save className="w-4 h-4" />
                {saving ? 'Saving...' : (lang === 'ar' ? 'حفظ التغييرات' : 'Save Settings')}
              </button>
            </div>
          )}
        </form>
      </div>

      {/* V2 Extension Readiness Card */}
      <div className="bg-gradient-to-br from-teal-900 to-slate-900 text-white rounded-2xl p-6 flex items-start gap-4">
        <div className="w-10 h-10 rounded-xl bg-teal-400/20 flex items-center justify-center shrink-0">
          <Sparkles className="w-5 h-5 text-teal-300" />
        </div>
        <div>
          <h4 className="font-bold text-sm">
            {lang === 'ar' ? 'الإصدار الثاني (v2) — جاهز لدمج قارئ الروشتات بالذكاء الاصطناعي (Roshtaty)' : 'Version 2.0 Ready — Roshtaty AI Prescription Reader Module'}
          </h4>
          <p className="text-xs text-teal-100/80 mt-1 leading-relaxed">
            {lang === 'ar'
              ? 'هذا الإصدار (v1) مخصص بالكامل لإدارة عمليات الصيدلية. قاعدة بيانات الأدوية والمواد الفعالة والتشغيلات مصممة ومهيأة للربط المباشر مع Gemini Vision API لقراءة الروشتات العربية والإنجليزية في الإصدار القادم.'
              : 'Version 1.0 focuses strictly on core pharmacy operations. The medicine catalog, active-ingredient index, and POS cart APIs are cleanly structured to plug in the Gemini Vision Arabic/English Prescription Reader in v2.'}
          </p>
        </div>
      </div>
    </div>
  );
};

