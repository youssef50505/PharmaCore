import React, { useEffect, useState } from 'react';
import { ShieldCheck, DatabaseBackup, Download, RotateCcw, FileText } from 'lucide-react';
import { apiDownload, apiRequest } from '../api';
import { useApp } from '../context/AppContext';

export const SecurityBackupPage: React.FC = () => {
  const { lang, notify } = useApp();
  const [logs, setLogs] = useState<any[]>([]);
  const [backups, setBackups] = useState<any[]>([]);
  const [fGroup, setFGroup] = useState('');
  const [fUser, setFUser] = useState('');
  const [fQ, setFQ] = useState('');
  const [fFrom, setFFrom] = useState('');
  const [fTo, setFTo] = useState('');

  const load = async () => {
    const qs = new URLSearchParams({ limit: '150' });
    if (fGroup) qs.set('group', fGroup);
    if (fUser) qs.set('username', fUser);
    if (fQ) qs.set('q', fQ);
    if (fFrom) qs.set('date_from', fFrom);
    if (fTo) qs.set('date_to', fTo);
    const [l, b] = await Promise.all([
      apiRequest<any[]>(`/api/security/audit-logs?${qs.toString()}`),
      apiRequest<any[]>('/api/security/backups'),
    ]);
    setLogs(l);
    setBackups(b);
  };

  useEffect(() => {
    load();
  }, [fGroup, fFrom, fTo]);

  const createBackup = async () => {
    try {
      const res = await apiRequest<{ filename: string; size_kb: number }>('/api/security/backup', { method: 'POST' });
      notify(lang === 'ar'
        ? `تم إنشاء نسخة احتياطية: ${res.filename} (${res.size_kb} ك.ب)`
        : `Database backup created: ${res.filename} (${res.size_kb} KB)`);
      load();
    } catch (err: any) {
      notify(err.message, 'error');
    }
  };

  const restoreBackup = async (filename: string) => {
    if (!confirm(lang === 'ar'
      ? `استعادة قاعدة البيانات من ${filename}؟ سيتم استبدال قاعدة البيانات الحالية بالكامل (مع الاحتفاظ بنسخة أمان).`
      : `Restore database from ${filename}? The whole current database will be replaced (a safety copy is kept).`)) return;
    try {
      // The server asks for the exact filename back, so a restore can never fire by accident.
      await apiRequest(`/api/security/restore/${encodeURIComponent(filename)}`, {
        method: 'POST',
        body: JSON.stringify({ confirm: filename }),
      });
      notify(lang === 'ar' ? `تمت الاستعادة من ${filename}. جارٍ التحديث...` : `Restored ${filename}. Refreshing...`, 'info');
      setTimeout(() => window.location.reload(), 1000);
    } catch (err: any) {
      notify(err.message, 'error');
    }
  };

  return (
    <div className="space-y-6">
      {/* Backup Control */}
      <div className="bg-white rounded-2xl border border-slate-200 p-6 flex flex-wrap items-center justify-between gap-4">
        <div className="flex items-start gap-3">
          <div className="w-11 h-11 rounded-2xl bg-teal-50 text-teal-700 flex items-center justify-center shrink-0">
            <ShieldCheck className="w-6 h-6" />
          </div>
          <div>
            <h3 className="font-bold text-slate-900">{lang === 'ar' ? 'الأمان والنسخ الاحتياطي لقاعدة البيانات' : 'Security Controls & Database Backups'}</h3>
            <p className="text-xs text-slate-500 mt-0.5">
              {lang === 'ar'
                ? 'تشفير كلمات المرور PBKDF2-SHA256 • جلسات JWT • صلاحيات حسب الدور • سجل تدقيق كامل'
                : 'PBKDF2-SHA256 password hashing • JWT Session Auth • Role-Based Access Control • Full Audit Logging'}
            </p>
          </div>
        </div>
        <button
          onClick={createBackup}
          className="inline-flex items-center gap-2 px-4 py-2.5 rounded-xl bg-teal-700 hover:bg-teal-800 text-white text-xs font-bold cursor-pointer"
        >
          <DatabaseBackup className="w-4 h-4" />
          {lang === 'ar' ? 'إنشاء نسخة احتياطية الآن' : 'Create Backup Snapshot Now'}
        </button>
      </div>

      {/* Backups List */}
      <div className="bg-white rounded-2xl border border-slate-200 p-5">
        <h4 className="font-bold text-sm text-slate-900 mb-3">{lang === 'ar' ? 'النسخ الاحتياطية المحفوظة' : 'Saved Database Backups'}</h4>
        {backups.length === 0 ? (
          <p className="text-xs text-slate-400">{lang === 'ar' ? 'لا توجد نسخ احتياطية حتى الآن. اضغط "إنشاء نسخة احتياطية الآن" بالأعلى.' : 'No backups created yet. Click "Create Backup Snapshot Now" above.'}</p>
        ) : (
          <div className="space-y-2">
            {backups.map((b) => (
              <div key={b.filename} className="p-3 rounded-xl bg-slate-50 flex flex-wrap items-center justify-between gap-2 text-xs">
                <div>
                  <div className="font-mono font-bold text-slate-800">{b.filename}</div>
                  <div className="text-slate-400">{b.size_kb} KB • <span dir="ltr">{new Date(b.created_at).toLocaleString(lang === 'ar' ? 'ar-EG' : 'en-US')}</span></div>
                </div>
                <div className="flex gap-2">
                  <button
                    onClick={() => apiDownload(`/api/security/backup/download/${encodeURIComponent(b.filename)}`, b.filename)}
                    className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg bg-white border border-slate-200 font-bold text-slate-700 cursor-pointer"
                  >
                    <Download className="w-3.5 h-3.5" /> {lang === 'ar' ? 'تحميل' : 'Download'}
                  </button>
                  <button
                    onClick={() => restoreBackup(b.filename)}
                    className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg bg-amber-50 border border-amber-200 font-bold text-amber-800 cursor-pointer"
                  >
                    <RotateCcw className="w-3.5 h-3.5" /> {lang === 'ar' ? 'استعادة' : 'Restore'}
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Audit Logs */}
      <div className="bg-white rounded-2xl border border-slate-200 overflow-x-auto">
        <div className="p-4 border-b border-slate-100 flex items-center gap-2 font-bold text-sm">
          <FileText className="w-4 h-4 text-teal-700" />
          {lang === 'ar' ? 'سجل التدقيق والنشاطات الأمنية' : 'System Audit Trail'}
        </div>
        <div className="p-3 border-b border-slate-100 flex flex-wrap gap-2 items-center text-xs">
          <select value={fGroup} onChange={(e) => setFGroup(e.target.value)} className="px-2 py-1.5 rounded-lg border border-slate-200 bg-white">
            <option value="">{lang === 'ar' ? 'كل الأنشطة' : 'All activity'}</option>
            <option value="sales">{lang === 'ar' ? 'المبيعات' : 'Sales'}</option>
            <option value="refunds">{lang === 'ar' ? 'المرتجعات' : 'Refunds'}</option>
            <option value="shifts">{lang === 'ar' ? 'الشفتات' : 'Shifts'}</option>
            <option value="prices">{lang === 'ar' ? 'تغيير الأسعار' : 'Price changes'}</option>
            <option value="staff">{lang === 'ar' ? 'الموظفين والدخول' : 'Staff and logins'}</option>
            <option value="sessions">{lang === 'ar' ? 'جلسات الجهاز (دخول/تبديل/قفل)' : 'Device sessions (login/switch/lock)'}</option>
            <option value="money">{lang === 'ar' ? 'المصروفات والمشتريات' : 'Expenses and purchases'}</option>
          </select>
          <input value={fUser} onChange={(e) => setFUser(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && load()} placeholder={lang === 'ar' ? 'اسم المستخدم' : 'Username'} className="px-2 py-1.5 rounded-lg border border-slate-200 w-32" />
          <input value={fQ} onChange={(e) => setFQ(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && load()} placeholder={lang === 'ar' ? 'بحث في التفاصيل' : 'Search details'} className="px-2 py-1.5 rounded-lg border border-slate-200 w-44" />
          <input type="date" value={fFrom} onChange={(e) => setFFrom(e.target.value)} className="px-2 py-1.5 rounded-lg border border-slate-200 bg-white" />
          <input type="date" value={fTo} onChange={(e) => setFTo(e.target.value)} className="px-2 py-1.5 rounded-lg border border-slate-200 bg-white" />
          <button onClick={load} className="px-3 py-1.5 rounded-lg bg-teal-700 text-white font-bold cursor-pointer">{lang === 'ar' ? 'بحث' : 'Search'}</button>
        </div>
        <table className="w-full text-xs">
          <thead className="bg-slate-50 text-slate-500 uppercase">
            <tr>
              <th className="px-4 py-2.5 text-start">{lang === 'ar' ? 'الوقت' : 'Time'}</th>
              <th className="px-4 py-2.5 text-start">{lang === 'ar' ? 'المستخدم' : 'User'}</th>
              <th className="px-4 py-2.5 text-start">{lang === 'ar' ? 'الإجراء' : 'Action'}</th>
              <th className="px-4 py-2.5 text-start">{lang === 'ar' ? 'التفاصيل' : 'Details'}</th>
              <th className="px-4 py-2.5 text-start">{lang === 'ar' ? 'الجلسة / IP' : 'Session / IP'}</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {logs.map((l) => (
              <tr key={l.id}>
                <td className="px-4 py-2.5 text-slate-400"><span dir="ltr">{new Date(l.created_at).toLocaleString(lang === 'ar' ? 'ar-EG' : 'en-US')}</span></td>
                <td className="px-4 py-2.5 font-mono font-bold text-slate-700">{l.username}</td>
                <td className="px-4 py-2.5">
                  <span className={`px-2 py-0.5 rounded-full font-bold ${l.severity === 'warning' ? 'bg-amber-100 text-amber-800' : 'bg-slate-100 text-slate-700'}`}>
                    {l.action}
                  </span>
                </td>
                <td className="px-4 py-2.5 text-slate-600">{l.details}</td>
                <td className="px-4 py-2.5 font-mono text-slate-400">{l.session_id ? <span className="text-teal-700 font-bold" dir="ltr">#{l.session_id} </span> : null}{l.ip_address}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
};
