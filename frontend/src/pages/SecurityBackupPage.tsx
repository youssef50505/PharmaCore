import React, { useEffect, useState } from 'react';
import { ShieldCheck, DatabaseBackup, Download, RotateCcw, FileText } from 'lucide-react';
import { apiDownload, apiRequest } from '../api';
import { useApp } from '../context/AppContext';

export const SecurityBackupPage: React.FC = () => {
  const { lang, notify } = useApp();
  const [logs, setLogs] = useState<any[]>([]);
  const [backups, setBackups] = useState<any[]>([]);

  const load = async () => {
    const [l, b] = await Promise.all([
      apiRequest<any[]>('/api/security/audit-logs'),
      apiRequest<any[]>('/api/security/backups'),
    ]);
    setLogs(l);
    setBackups(b);
  };

  useEffect(() => {
    load();
  }, []);

  const createBackup = async () => {
    try {
      const res = await apiRequest<{ filename: string; size_kb: number }>('/api/security/backup', { method: 'POST' });
      notify(`Database backup created: ${res.filename} (${res.size_kb} KB)`);
      load();
    } catch (err: any) {
      notify(err.message, 'error');
    }
  };

  const restoreBackup = async (filename: string) => {
    if (!confirm(`Restore database from ${filename}? Current unsaved changes will be replaced.`)) return;
    try {
      await apiRequest(`/api/security/restore/${encodeURIComponent(filename)}`, { method: 'POST' });
      notify(`Restored ${filename}. Refreshing...`, 'info');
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
              PBKDF2-SHA256 password hashing • JWT Session Auth • Role-Based Access Control • Full Audit Logging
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
          <p className="text-xs text-slate-400">No backups created yet. Click "Create Backup Snapshot Now" above.</p>
        ) : (
          <div className="space-y-2">
            {backups.map((b) => (
              <div key={b.filename} className="p-3 rounded-xl bg-slate-50 flex flex-wrap items-center justify-between gap-2 text-xs">
                <div>
                  <div className="font-mono font-bold text-slate-800">{b.filename}</div>
                  <div className="text-slate-400">{b.size_kb} KB • {new Date(b.created_at).toLocaleString()}</div>
                </div>
                <div className="flex gap-2">
                  <button
                    onClick={() => apiDownload(`/api/security/backup/download/${encodeURIComponent(b.filename)}`, b.filename)}
                    className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg bg-white border border-slate-200 font-bold text-slate-700 cursor-pointer"
                  >
                    <Download className="w-3.5 h-3.5" /> Download
                  </button>
                  <button
                    onClick={() => restoreBackup(b.filename)}
                    className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg bg-amber-50 border border-amber-200 font-bold text-amber-800 cursor-pointer"
                  >
                    <RotateCcw className="w-3.5 h-3.5" /> Restore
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
        <table className="w-full text-xs">
          <thead className="bg-slate-50 text-slate-500 uppercase">
            <tr>
              <th className="px-4 py-2.5 text-start">Time</th>
              <th className="px-4 py-2.5 text-start">User</th>
              <th className="px-4 py-2.5 text-start">Action</th>
              <th className="px-4 py-2.5 text-start">Details</th>
              <th className="px-4 py-2.5 text-start">IP</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {logs.map((l) => (
              <tr key={l.id}>
                <td className="px-4 py-2.5 text-slate-400">{new Date(l.created_at).toLocaleString()}</td>
                <td className="px-4 py-2.5 font-mono font-bold text-slate-700">{l.username}</td>
                <td className="px-4 py-2.5">
                  <span className={`px-2 py-0.5 rounded-full font-bold ${l.severity === 'warning' ? 'bg-amber-100 text-amber-800' : 'bg-slate-100 text-slate-700'}`}>
                    {l.action}
                  </span>
                </td>
                <td className="px-4 py-2.5 text-slate-600">{l.details}</td>
                <td className="px-4 py-2.5 font-mono text-slate-400">{l.ip_address}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
};
