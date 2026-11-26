import React, { useEffect, useState } from 'react';
import { Plus, Clock, UserCheck, X } from 'lucide-react';
import { apiRequest } from '../api';
import { useApp } from '../context/AppContext';

export const EmployeesPage: React.FC = () => {
  const { user, lang, t, pick, money, branches, notify } = useApp();
  const [users, setUsers] = useState<any[]>([]);
  const [attendance, setAttendance] = useState<any[]>([]);
  const [modalOpen, setModalOpen] = useState(false);
  const [form, setForm] = useState({
    username: '',
    password: '',
    full_name_en: '',
    full_name_ar: '',
    email: '',
    phone: '',
    role: 'pharmacist',
    branch_id: branches[0]?.id || 1,
    salary: 10000,
    shift_schedule: 'Morning (09:00 - 17:00)',
  });

  const load = async () => {
    const [u, att] = await Promise.all([
      apiRequest<any[]>('/api/users'),
      apiRequest<any[]>('/api/attendance'),
    ]);
    setUsers(u);
    setAttendance(att);
  };

  useEffect(() => {
    load();
  }, []);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      await apiRequest('/api/users', {
        method: 'POST',
        body: JSON.stringify({ ...form, branch_id: Number(form.branch_id), salary: Number(form.salary) }),
      });
      notify('Employee account created');
      setModalOpen(false);
      load();
    } catch (err: any) {
      notify(err.message, 'error');
    }
  };

  const toggleActive = async (u: any) => {
    try {
      await apiRequest(`/api/users/${u.id}`, {
        method: 'PUT',
        body: JSON.stringify({ is_active: !u.is_active }),
      });
      notify(`Account ${u.username} ${u.is_active ? 'deactivated' : 'activated'}`);
      load();
    } catch (err: any) {
      notify(err.message, 'error');
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h3 className="font-bold text-slate-900">{lang === 'ar' ? 'فريق العمل والصلاحيات' : 'Employees & Role-Based Access'}</h3>
          <p className="text-xs text-slate-500">{lang === 'ar' ? 'إدارة الحسابات والورديات وأداء المبيعات' : 'Manage staff accounts, shift schedules, and cashier performance'}</p>
        </div>
        {user?.role === 'admin' && (
          <button
            onClick={() => setModalOpen(true)}
            className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-teal-700 hover:bg-teal-800 text-white text-xs font-bold cursor-pointer"
          >
            <Plus className="w-4 h-4" />
            {lang === 'ar' ? 'إضافة موظف' : 'Add Employee'}
          </button>
        )}
      </div>

      {/* Staff Table */}
      <div className="bg-white rounded-2xl border border-slate-200 overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="bg-slate-50 text-xs text-slate-500 uppercase border-b border-slate-200">
            <tr>
              <th className="px-4 py-3 text-start">Employee</th>
              <th className="px-4 py-3 text-start">Role & Branch</th>
              <th className="px-4 py-3 text-start">Shift Schedule</th>
              <th className="px-4 py-3 text-end">Sales Performance</th>
              {user?.role === 'admin' && <th className="px-4 py-3 text-end">Salary</th>}
              <th className="px-4 py-3 text-center">Status</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {users.map((u) => (
              <tr key={u.id} className="hover:bg-slate-50">
                <td className="px-4 py-3">
                  <div className="font-bold text-slate-900">{pick(u.full_name_en, u.full_name_ar)}</div>
                  <div className="text-xs font-mono text-slate-400">@{u.username} • {u.phone}</div>
                </td>
                <td className="px-4 py-3">
                  <span className="px-2 py-0.5 rounded-full bg-teal-50 text-teal-800 text-xs font-bold">{t(`role_${u.role}`)}</span>
                  <div className="text-[11px] text-slate-500 mt-0.5">{pick(u.branch_name_en, u.branch_name_ar)}</div>
                </td>
                <td className="px-4 py-3 text-xs text-slate-600">{u.shift_schedule}</td>
                <td className="px-4 py-3 text-end text-xs">
                  <div className="font-bold text-slate-900">{money(u.sales_total)}</div>
                  <div className="text-slate-400">{u.sales_count} tx</div>
                </td>
                {user?.role === 'admin' && <td className="px-4 py-3 text-end text-xs font-semibold">{money(u.salary)}</td>}
                <td className="px-4 py-3 text-center">
                  <button
                    disabled={user?.role !== 'admin' || u.id === user?.id}
                    onClick={() => toggleActive(u)}
                    className={`px-2.5 py-1 rounded-full text-[11px] font-bold cursor-pointer disabled:cursor-default ${
                      u.is_active ? 'bg-emerald-100 text-emerald-800' : 'bg-rose-100 text-rose-700'
                    }`}
                  >
                    {u.is_active ? 'Active' : 'Disabled'}
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {/* Attendance */}
      <div className="bg-white rounded-2xl border border-slate-200 overflow-x-auto">
        <div className="p-4 border-b border-slate-100 flex items-center gap-2 font-bold text-sm">
          <Clock className="w-4 h-4 text-teal-700" />
          {lang === 'ar' ? 'سجل الحضور والانصراف' : 'Employee Attendance & Shift Log'}
        </div>
        <table className="w-full text-sm">
          <thead className="bg-slate-50 text-xs text-slate-500 uppercase">
            <tr>
              <th className="px-4 py-2.5 text-start">Employee</th>
              <th className="px-4 py-2.5 text-start">Branch</th>
              <th className="px-4 py-2.5 text-start">Date</th>
              <th className="px-4 py-2.5 text-start">Check In</th>
              <th className="px-4 py-2.5 text-start">Check Out</th>
              <th className="px-4 py-2.5 text-center">Status</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100 text-xs">
            {attendance.map((a) => (
              <tr key={a.id}>
                <td className="px-4 py-2.5 font-semibold">{pick(a.user_name_en, a.user_name_ar)}</td>
                <td className="px-4 py-2.5 text-slate-600">{a.branch_name_en}</td>
                <td className="px-4 py-2.5">{a.work_date}</td>
                <td className="px-4 py-2.5 font-mono">{a.check_in ? new Date(a.check_in).toLocaleTimeString() : '-'}</td>
                <td className="px-4 py-2.5 font-mono">{a.check_out ? new Date(a.check_out).toLocaleTimeString() : 'Active'}</td>
                <td className="px-4 py-2.5 text-center">
                  <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-emerald-50 text-emerald-700 font-bold uppercase">
                    <UserCheck className="w-3 h-3" /> {a.status}
                  </span>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {/* Add User Modal */}
      {modalOpen && (
        <div className="fixed inset-0 bg-slate-900/50 z-50 flex items-center justify-center p-4">
          <div className="bg-white rounded-3xl w-full max-w-lg p-6 shadow-2xl">
            <div className="flex justify-between items-center mb-4">
              <h3 className="font-bold">Add Employee Account</h3>
              <button onClick={() => setModalOpen(false)}><X className="w-5 h-5" /></button>
            </div>
            <form onSubmit={handleCreate} className="grid grid-cols-2 gap-3 text-sm">
              <input required placeholder="Username *" value={form.username} onChange={(e) => setForm({ ...form, username: e.target.value })} className="px-3 py-2 rounded-xl border border-slate-200" />
              <input required type="password" placeholder="Password *" value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} className="px-3 py-2 rounded-xl border border-slate-200" />
              <input required placeholder="Full Name (EN) *" value={form.full_name_en} onChange={(e) => setForm({ ...form, full_name_en: e.target.value })} className="px-3 py-2 rounded-xl border border-slate-200" />
              <input required placeholder="الاسم بالكامل (AR) *" value={form.full_name_ar} onChange={(e) => setForm({ ...form, full_name_ar: e.target.value })} className="px-3 py-2 rounded-xl border border-slate-200" />
              <select value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value })} className="px-3 py-2 rounded-xl border border-slate-200 bg-white">
                <option value="admin">Administrator</option>
                <option value="pharmacist">Pharmacist</option>
                <option value="cashier">Cashier</option>
                <option value="inventory_manager">Inventory Manager</option>
              </select>
              <select value={form.branch_id} onChange={(e) => setForm({ ...form, branch_id: Number(e.target.value) })} className="px-3 py-2 rounded-xl border border-slate-200 bg-white">
                {branches.map((b) => <option key={b.id} value={b.id}>{pick(b.name_en, b.name_ar)}</option>)}
              </select>
              <input type="number" placeholder="Monthly Salary (EGP)" value={form.salary} onChange={(e) => setForm({ ...form, salary: Number(e.target.value) })} className="px-3 py-2 rounded-xl border border-slate-200" />
              <input placeholder="Phone" value={form.phone} onChange={(e) => setForm({ ...form, phone: e.target.value })} className="px-3 py-2 rounded-xl border border-slate-200" />
              <input placeholder="Shift Schedule" value={form.shift_schedule} onChange={(e) => setForm({ ...form, shift_schedule: e.target.value })} className="col-span-2 px-3 py-2 rounded-xl border border-slate-200" />
              <div className="col-span-2 flex justify-end gap-2 pt-2">
                <button type="button" onClick={() => setModalOpen(false)} className="px-4 py-2 rounded-xl border border-slate-200 text-xs font-bold">Cancel</button>
                <button type="submit" className="px-5 py-2 rounded-xl bg-teal-700 text-white text-xs font-bold">Create Account</button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
};
