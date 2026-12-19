import React, { useCallback, useEffect, useState } from 'react';
import { KeyRound, X } from 'lucide-react';
import { apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { useDialogA11y } from '@/shared/hooks/useDialogA11y';
import { isOwnerRole } from '@/shared/lib/roles';

export interface LicenseStatus {
  state: 'off' | 'unlicensed' | 'valid' | 'expiring' | 'grace' | 'expired' | 'invalid' | 'wrong_machine';
  writable: boolean;
  machine_id: string;
  customer: string;
  expires_at: string | null;
  days_left: number | null;
  grace_ends_at: string | null;
  message: string;
}

const WARN_STATES = new Set(['expiring', 'grace', 'expired', 'unlicensed', 'invalid', 'wrong_machine']);

export function licenseNeedsAttention(s: unknown): s is LicenseStatus {
  return !!s && typeof s === 'object' && typeof (s as LicenseStatus).state === 'string' && WARN_STATES.has((s as LicenseStatus).state);
}

export function licenseText(s: LicenseStatus, ar: boolean): string {
  const d = s.days_left ?? 0;
  switch (s.state) {
    case 'expiring':
      return ar ? `الترخيص بينتهي بعد ${d} يوم. جدّده قريب.` : `The license ends in ${d} day(s). Renew it soon.`;
    case 'grace':
      return ar
        ? `الترخيص انتهى. البرنامج شغال لحد ${s.grace_ends_at} وبعدها هيبقى للقراءة فقط. جدّد الترخيص.`
        : `The license expired. The app keeps working until ${s.grace_ends_at}, then becomes read-only. Renew now.`;
    case 'expired':
      return ar ? 'الترخيص منتهي: البرنامج للقراءة فقط (عرض وطباعة ونسخ احتياطي وتصدير). فعّل ترخيص جديد.' : 'The license has expired: the app is read-only (view, print, back up, export). Install a renewed license.';
    case 'wrong_machine':
      return ar ? 'الترخيص ده متصدّر لجهاز تاني. البرنامج للقراءة فقط.' : 'This license was issued for a different computer. The app is read-only.';
    case 'invalid':
      return ar ? 'ملف الترخيص مش صالح. البرنامج للقراءة فقط.' : 'The license file is not valid. The app is read-only.';
    default:
      return ar ? 'لا يوجد ترخيص مفعّل. البرنامج للقراءة فقط لحد ما تفعّل ترخيص.' : 'No license is active. The app is read-only until you activate one.';
  }
}

const ActivateDialog: React.FC<{ status: LicenseStatus; onClose: () => void; onDone: () => void }> = ({ status, onClose, onDone }) => {
  const { lang, notify } = useApp();
  const ar = lang === 'ar';
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  const ref = useDialogA11y<HTMLFormElement>(onClose);

  const pickFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0];
    if (f) setText(await f.text());
  };
  const copy = () => {
    void navigator.clipboard?.writeText(status.machine_id).then(() => notify(ar ? 'تم نسخ كود الجهاز' : 'Machine code copied'), () => undefined);
  };
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    try {
      await apiRequest('/api/license/activate', { method: 'POST', body: JSON.stringify({ license: text }) });
      notify(ar ? 'تم تفعيل الترخيص' : 'License activated');
      onDone();
    } catch (err: any) {
      notify(err.message, 'error');
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="fixed inset-0 bg-slate-900/50 z-50 flex items-center justify-center p-4">
      <form ref={ref} role="dialog" aria-modal="true" aria-labelledby="lic-title" onSubmit={submit} className="bg-white rounded-3xl w-full max-w-md p-6 shadow-2xl space-y-3">
        <div className="flex justify-between items-center">
          <h3 id="lic-title" className="font-bold">{ar ? 'تفعيل الترخيص' : 'Activate license'}</h3>
          <button type="button" onClick={onClose} aria-label={ar ? 'إغلاق' : 'Close'}><X className="w-5 h-5" /></button>
        </div>
        <p className="text-xs text-slate-600">{ar ? 'ابعت كود الجهاز ده للشركة، وهتستلم ملف ترخيص. اختار الملف هنا.' : 'Send this machine code to the vendor. You will get a license file. Choose it here.'}</p>
        <div className="flex items-center gap-2">
          <code dir="ltr" data-testid="machine-code" className="flex-1 rounded-xl bg-slate-100 px-3 py-2 text-sm font-bold tracking-wider">{status.machine_id}</code>
          <button type="button" onClick={copy} className="px-3 py-2 rounded-xl border border-slate-200 text-xs font-bold">{ar ? 'نسخ' : 'Copy'}</button>
        </div>
        <input type="file" accept=".license,.json,application/json" onChange={pickFile} aria-label={ar ? 'ملف الترخيص' : 'License file'} className="block w-full text-xs" />
        <textarea dir="ltr" rows={4} value={text} onChange={(e) => setText(e.target.value)} aria-label={ar ? 'نص الترخيص' : 'License text'} placeholder={ar ? 'أو الصق محتوى الملف هنا' : 'Or paste the file contents here'} className="w-full px-3 py-2 rounded-xl border border-slate-200 text-xs font-mono" />
        <div className="flex justify-end gap-2 pt-1">
          <button type="button" onClick={onClose} className="px-4 py-2 rounded-xl border border-slate-200 text-xs font-bold">{ar ? 'إلغاء' : 'Cancel'}</button>
          <button disabled={busy || !text.trim()} type="submit" className="px-5 py-2 rounded-xl bg-teal-700 text-white text-xs font-bold disabled:opacity-60">{ar ? 'تفعيل' : 'Activate'}</button>
        </div>
      </form>
    </div>
  );
};

/** Warning strip for the license. Silent while licensing is off or the license is healthy. The owner gets the activate button. */
export const LicenseBanner: React.FC = () => {
  const { lang, user } = useApp();
  const ar = lang === 'ar';
  const [status, setStatus] = useState<LicenseStatus | null>(null);
  const [open, setOpen] = useState(false);

  const load = useCallback(async () => {
    try {
      const s = await apiRequest<LicenseStatus>('/api/license/status');
      setStatus(licenseNeedsAttention(s) ? s : null);
    } catch {
      setStatus(null); // a failed status call never blocks the screen
    }
  }, []);
  useEffect(() => {
    void load();
  }, [load]);

  if (!status) return null;
  const hard = !status.writable;
  const tone = hard ? 'border-rose-300 bg-rose-50 text-rose-900' : 'border-amber-300 bg-amber-50 text-amber-900';
  return (
    <>
      <div role="status" data-testid="license-banner" className={`mb-4 flex items-center gap-2 rounded-xl border px-3 py-2 text-xs font-bold ${tone}`}>
        <KeyRound className="h-4 w-4 shrink-0" aria-hidden="true" />
        <span className="flex-1">{licenseText(status, ar)}</span>
        {isOwnerRole(user?.role) && (
          <button type="button" onClick={() => setOpen(true)} className="shrink-0 rounded-lg bg-white border border-slate-200 px-3 py-1 text-xs font-bold">{ar ? 'تفعيل ترخيص' : 'Activate license'}</button>
        )}
      </div>
      {open && <ActivateDialog status={status} onClose={() => setOpen(false)} onDone={() => { setOpen(false); void load(); }} />}
    </>
  );
};
