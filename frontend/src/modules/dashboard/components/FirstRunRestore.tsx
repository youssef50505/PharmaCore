import React, { useEffect, useRef, useState } from 'react';
import { ArrowLeft, ArrowRight, DatabaseBackup, FileUp, Loader2, ShieldCheck } from 'lucide-react';
import { apiRequest } from '@/shared/api/api';
import { getSetupCode, setSetupCode, setupHeaders } from '@/modules/dashboard/components/setupCode';
import { useApp } from '@/shared/state/AppContext';
import { formatSize, formatNum } from '@/shared/i18n/i18n';
import { DialogBox } from '@/shared/ui/DialogBox';
import { useSubmitGuard } from '@/shared/hooks/useSubmitGuard';
import { isRefusal } from '@/shared/api/refusal';

interface BackupFile { filename: string; size_kb: number; created_at: string }
interface UploadReport { filename: string; integrity?: string; tables?: string[]; counts?: Record<string, number> }

/** First-run restore: shown instead of the setup wizard when the owner has a backup from the old
 * machine or system. Upload (validated on the server before it is kept) or pick a snapshot already
 * on this machine, confirm by typing the exact filename, restore, then sign in. */
export const FirstRunRestore: React.FC<{ onBack: () => void }> = ({ onBack }) => {
  const { lang, notify } = useApp();
  const ar = lang === 'ar';
  const [backups, setBackups] = useState<BackupFile[] | null>(null);
  const [uploaded, setUploaded] = useState<UploadReport | null>(null);
  const [confirming, setConfirming] = useState<string | null>(null);
  const [confirmText, setConfirmText] = useState('');
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);
  const [error, setError] = useState('');
  const inputRef = useRef<HTMLInputElement>(null);
  const guard = useSubmitGuard();
  // The code the server printed in its console (#1975). Nothing here loads until it is entered.
  const [code, setCode] = useState(getSetupCode());
  const [codeReady, setCodeReady] = useState(!!getSetupCode());

  const load = async () => {
    try {
      setBackups(await apiRequest<BackupFile[]>('/api/setup/backups', { headers: setupHeaders() }));
    } catch (e: any) {
      if (isRefusal(e, 'setup_already_done')) { window.location.reload(); return; }
      setBackups([]);
    }
  };

  useEffect(() => { if (codeReady) load(); }, [codeReady]);

  const upload = (file: File) => guard(async () => {
    setBusy(true);
    setError('');
    setUploaded(null);
    try {
      const fd = new FormData();
      fd.append('file', file);
      const rep = await apiRequest<UploadReport>('/api/setup/restore-upload', { method: 'POST', headers: setupHeaders(), body: fd });
      setUploaded(rep);
      load();
    } catch (e: any) {
      setError(String(e?.message || ''));
    } finally {
      setBusy(false);
      if (inputRef.current) inputRef.current.value = '';
    }
  });

  const restore = (filename: string) => guard(async () => {
    setBusy(true);
    setError('');
    try {
      await apiRequest(`/api/setup/restore/${encodeURIComponent(filename)}`, {
        method: 'POST', headers: setupHeaders(), body: JSON.stringify({ confirm: filename }),
      });
      setDone(true);
      setConfirming(null);
    } catch (e: any) {
      const m = String(e?.message || '');
      if (isRefusal(e, 'setup_already_done')) { window.location.reload(); return; }
      setError(m);
      setConfirming(null);
    } finally {
      setBusy(false);
    }
  });

  if (done) {
    return (
      <div className="text-center space-y-4 py-6" data-testid="first-run-restore-done">
        <ShieldCheck size={44} className="mx-auto text-teal-400" />
        <h2 className="font-bold text-lg">{ar ? 'تمت الاستعادة بنجاح' : 'Backup restored'}</h2>
        <p className="text-slate-400 text-sm">{ar ? 'بياناتك رجعت زي ما كانت. سجّل دخولك بحسابك القديم.' : 'Your data is back as it was. Sign in with your old account.'}</p>
        <button onClick={() => window.location.reload()}
          className="bg-teal-600 hover:bg-teal-500 text-white font-bold rounded-xl px-6 py-2.5">
          {ar ? 'صفحة الدخول' : 'Go to sign-in'}
        </button>
      </div>
    );
  }

  const codeField = (
    <label className="block">
      <span className="block text-sm font-semibold text-slate-300 mb-1">
        {ar ? 'كود الإعداد (من كونسول السيرفر)' : 'Setup code (from the server console)'}
      </span>
      <div className="flex gap-2">
        <input
          value={code}
          onChange={(e) => { setCode(e.target.value); setSetupCode(e.target.value); }}
          dir="ltr"
          autoComplete="off"
          spellCheck={false}
          className="flex-1 rounded-xl bg-slate-800 border border-slate-700 text-white px-4 py-2.5 font-mono focus:outline-none focus:border-teal-500"
        />
        {!codeReady && (
          <button
            type="button"
            onClick={() => { setSetupCode(code); setCodeReady(true); }}
            disabled={!code.trim()}
            className="px-4 py-2.5 rounded-xl bg-teal-600 text-white font-bold disabled:opacity-50"
          >
            {ar ? 'متابعة' : 'Continue'}
          </button>
        )}
      </div>
      <span className="block text-xs text-slate-400 mt-1">
        {ar
          ? 'الكود بيظهر مرة واحدة في كونسول السيرفر أول ما يقوم، ومحتاج مرة واحدة بس.'
          : 'The code is printed once in the server console when the server starts, and it is needed once.'}
      </span>
    </label>
  );

  if (!codeReady) {
    return (
      <div className="space-y-4" data-testid="first-run-restore">
        <p className="text-slate-400 text-sm">
          {ar ? 'قبل ما ترفع نسخة أو تسترجع، اكتب كود الإعداد اللي ظهر في كونسول السيرفر.'
              : 'Before uploading or restoring, enter the setup code printed in the server console.'}
        </p>
        {codeField}
      </div>
    );
  }

  return (
    <div className="space-y-4" data-testid="first-run-restore">
      {codeField}
      <p className="text-slate-400 text-sm">
        {ar ? 'عندك نسخة احتياطية من PharmaCore على جهاز تاني؟ ارفعها هنا واسترجعها بدل ما تبدأ من الصفر.'
            : 'Have a PharmaCore backup from another machine? Upload it here and restore it instead of starting empty.'}
      </p>

      <label className={`flex items-center justify-center gap-2 rounded-2xl border-2 border-dashed border-slate-700 hover:border-teal-500 px-4 py-5 cursor-pointer ${busy ? 'opacity-50 pointer-events-none' : ''}`}>
        <FileUp size={18} className="text-teal-400" />
        <span className="text-sm">{ar ? 'ارفع ملف النسخة الاحتياطية (.db أو .dump)' : 'Upload the backup file (.db or .dump)'}</span>
        <input ref={inputRef} type="file" accept=".db,.dump,.enc" className="hidden" data-testid="first-run-upload"
          onChange={(e) => e.target.files?.[0] && upload(e.target.files[0])} />
      </label>

      {uploaded && (
        <div className="rounded-2xl bg-slate-800 border border-teal-900 p-4 space-y-2" data-testid="first-run-upload-report">
          <p className="text-sm font-bold text-teal-300">{ar ? 'الملف سليم وجاهز للاسترجاع' : 'The file is valid and ready to restore'}</p>
          <p className="text-xs text-slate-400 font-mono" dir="ltr">{uploaded.filename}</p>
          <p className="text-xs text-slate-400">
            {ar ? `${formatNum(uploaded.tables?.length ?? 0, lang)} جدول، ${formatNum(uploaded.counts?.users ?? 0, lang)} مستخدم، ${formatNum(uploaded.counts?.medicines ?? 0, lang)} صنف`
                : `${formatNum(uploaded.tables?.length ?? 0, lang)} tables, ${formatNum(uploaded.counts?.users ?? 0, lang)} users, ${formatNum(uploaded.counts?.medicines ?? 0, lang)} medicines`}
          </p>
          <button onClick={() => { setConfirming(uploaded.filename); setConfirmText(''); }}
            className="w-full bg-teal-600 hover:bg-teal-500 text-white font-bold rounded-xl px-4 py-2.5 text-sm"
            data-testid="first-run-restore-uploaded">
            {ar ? 'استرجاع هذه النسخة' : 'Restore this backup'}
          </button>
        </div>
      )}

      {backups === null ? (
        <p className="text-center text-slate-500 text-sm"><Loader2 size={16} className="inline animate-spin" /></p>
      ) : backups.length > 0 ? (
        <div className="space-y-2">
          <p className="text-xs font-semibold text-slate-400">{ar ? 'نسخ موجودة على هذا الجهاز' : 'Backups already on this machine'}</p>
          {backups.map((b) => (
            <div key={b.filename} className="flex items-center gap-3 rounded-xl bg-slate-800 border border-slate-700 px-3.5 py-2.5">
              <DatabaseBackup size={16} className="text-slate-400 shrink-0" />
              <div className="flex-1 min-w-0">
                <p className="text-xs font-mono text-slate-300 truncate" dir="ltr">{b.filename}</p>
                <p className="text-[11px] text-slate-500">{formatSize(b.size_kb * 1024, lang)}</p>
              </div>
              <button onClick={() => { setConfirming(b.filename); setConfirmText(''); }}
                className="text-xs font-bold text-teal-400 hover:text-teal-300 px-2 py-1"
                data-testid={`first-run-restore-${b.filename}`}>
                {ar ? 'استرجاع' : 'Restore'}
              </button>
            </div>
          ))}
        </div>
      ) : null}

      {error && <p className="text-sm text-red-400 bg-red-950/40 border border-red-900 rounded-xl px-3 py-2">{error}</p>}

      <button onClick={onBack} className="flex items-center gap-1 text-slate-400 hover:text-white text-sm px-1 py-2">
        {ar ? <ArrowRight size={16} /> : <ArrowLeft size={16} />} {ar ? 'رجوع للإعداد' : 'Back to setup'}
      </button>

      {confirming && (
        <div className="fixed inset-0 z-50 bg-black/60 flex items-center justify-center p-4">
          <DialogBox onClose={() => !busy && setConfirming(null)} labelledBy="first-run-confirm-title"
            className="bg-slate-900 rounded-3xl w-full max-w-md p-6 border border-slate-700 space-y-4 text-white">
            <h3 id="first-run-confirm-title" className="font-bold">{ar ? 'تأكيد الاسترجاع' : 'Confirm the restore'}</h3>
            <p className="text-sm text-slate-400">
              {ar ? 'ده هيستبدل قاعدة البيانات الفاضية بالنسخة دي. اكتب اسم الملف بالظبط للتأكيد:'
                  : 'This replaces the empty database with this snapshot. Type the exact filename to confirm:'}
            </p>
            <p className="text-xs font-mono text-teal-300 break-all" dir="ltr">{confirming}</p>
            <input value={confirmText} onChange={(e) => setConfirmText(e.target.value)} dir="ltr"
              className="w-full rounded-xl bg-slate-800 border border-slate-700 text-white px-4 py-2.5 font-mono text-sm focus:outline-none focus:border-teal-500"
              data-testid="first-run-confirm-input" />
            <div className="flex gap-2 justify-end">
              <button onClick={() => setConfirming(null)} disabled={busy}
                className="px-4 py-2 rounded-xl border border-slate-700 text-sm">{ar ? 'إلغاء' : 'Cancel'}</button>
              <button onClick={() => restore(confirming)} disabled={busy || confirmText !== confirming}
                className="px-4 py-2 rounded-xl bg-teal-600 hover:bg-teal-500 disabled:opacity-40 font-bold text-sm"
                data-testid="first-run-confirm-go">
                {busy ? <Loader2 size={16} className="animate-spin" /> : (ar ? 'استرجاع' : 'Restore')}
              </button>
            </div>
          </DialogBox>
        </div>
      )}
    </div>
  );
};
