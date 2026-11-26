import React, { useEffect, useState } from 'react';
import { Plus, FileDown } from 'lucide-react';
import { BarChart, Bar, XAxis, YAxis, Tooltip, ResponsiveContainer, CartesianGrid } from 'recharts';
import { apiDownload, apiRequest } from '../api';
import { useApp } from '../context/AppContext';

export const FinancePage: React.FC = () => {
  const { lang, pick, money, branches, selectedBranchId, notify } = useApp();
  const [days, setDays] = useState(30);
  const [dFrom, setDFrom] = useState('');
  const [dTo, setDTo] = useState('');
  const [data, setData] = useState<any>(null);
  const [expForm, setExpForm] = useState({
    branch_id: selectedBranchId || branches[0]?.id || 1,
    category: 'utilities',
    description: '',
    amount: 500,
    payment_method: 'cash',
  });

  const load = async () => {
    const qs = new URLSearchParams({ days: String(days) });
    if (dFrom && dTo) { qs.set('date_from', dFrom); qs.set('date_to', dTo); }
    if (selectedBranchId) qs.set('branch_id', String(selectedBranchId));
    const res = await apiRequest(`/api/finance/summary?${qs.toString()}`);
    setData(res);
  };

  useEffect(() => {
    load();
  }, [days, selectedBranchId, dFrom, dTo]);

  const handleDelete = async (id: number) => {
    if (!window.confirm(lang === 'ar' ? 'حذف المصروف؟' : 'Delete this expense?')) return;
    try {
      await apiRequest(`/api/finance/expenses/${id}`, { method: 'DELETE' });
      notify(lang === 'ar' ? 'تم الحذف' : 'Expense deleted');
      load();
    } catch (err: any) {
      notify(err.message, 'error');
    }
  };

  const handleAddExpense = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      await apiRequest('/api/finance/expenses', {
        method: 'POST',
        body: JSON.stringify({ ...expForm, branch_id: Number(expForm.branch_id), amount: Number(expForm.amount) }),
      });
      notify('Expense recorded');
      setExpForm({ ...expForm, description: '', amount: 500 });
      load();
    } catch (err: any) {
      notify(err.message, 'error');
    }
  };

  const pnl = data?.pnl || {};

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="inline-flex rounded-xl bg-white border border-slate-200 p-1">
          {[7, 30, 90, 365].map((d) => (
            <button
              key={d}
              onClick={() => { setDays(d); setDFrom(''); setDTo(''); }}
              className={`px-3.5 py-1.5 rounded-lg text-xs font-bold cursor-pointer ${
                days === d ? 'bg-teal-700 text-white' : 'text-slate-600'
              }`}
            >
              {d}d
            </button>
          ))}
        </div>
        <div className="flex items-center gap-2 text-xs">
          <input type="date" value={dFrom} onChange={(e) => setDFrom(e.target.value)} className="px-2 py-1.5 rounded-lg border border-slate-200 bg-white" />
          <span className="text-slate-400">{lang === 'ar' ? 'إلى' : 'to'}</span>
          <input type="date" value={dTo} onChange={(e) => setDTo(e.target.value)} className="px-2 py-1.5 rounded-lg border border-slate-200 bg-white" />
        </div>
        <button
          onClick={() => apiDownload('/api/reports/export?report_type=financial&fmt=pdf', 'financial_report.pdf')}
          className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-teal-700 text-white text-xs font-bold cursor-pointer"
        >
          <FileDown className="w-4 h-4" />
          {lang === 'ar' ? 'تصدير التقرير المالي PDF' : 'Financial PDF'}
        </button>
      </div>

      {/* P&L Cards */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
        <div className="bg-white p-4 rounded-2xl border border-slate-200">
          <div className="text-xs font-semibold text-slate-500">{lang === 'ar' ? 'إجمالي الإيرادات' : 'Gross Revenue'}</div>
          <div className="text-2xl font-extrabold text-slate-900 mt-1">{money(pnl.revenue)}</div>
          <div className="text-[11px] text-slate-400">COGS: {money(pnl.cogs)}</div>
        </div>
        <div className="bg-white p-4 rounded-2xl border border-slate-200">
          <div className="text-xs font-semibold text-slate-500">{lang === 'ar' ? 'إجمالي الربح' : 'Gross Profit'}</div>
          <div className="text-2xl font-extrabold text-teal-700 mt-1">{money(pnl.gross_profit)}</div>
          <div className="text-[11px] text-teal-600 font-semibold">Margin: {pnl.gross_margin_pct || 0}%</div>
        </div>
        <div className="bg-white p-4 rounded-2xl border border-slate-200">
          <div className="text-xs font-semibold text-slate-500">{lang === 'ar' ? 'المصروفات التشغيلية' : 'Operating Expenses'}</div>
          <div className="text-2xl font-extrabold text-amber-700 mt-1">{money(pnl.operating_expenses)}</div>
          <div className="text-[11px] text-slate-400">Payroll/mo: {money(pnl.monthly_payroll_commitment)}</div>
        </div>
        <div className="bg-white p-4 rounded-2xl border border-slate-200">
          <div className="text-xs font-semibold text-slate-500">{lang === 'ar' ? 'صافي الربح' : 'Net Profit (P&L)'}</div>
          <div className={`text-2xl font-extrabold mt-1 ${(pnl.net_profit || 0) >= 0 ? 'text-emerald-700' : 'text-rose-600'}`}>
            {money(pnl.net_profit)}
          </div>
          <div className="text-[11px] text-rose-600">Supplier Debts: {money(pnl.supplier_debts)}</div>
        </div>
      </div>

      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4 text-xs">
        <div className="bg-white p-3 rounded-2xl border border-slate-200">
          <div className="font-semibold text-slate-500">{lang === 'ar' ? 'هامش صافي الربح' : 'Net margin'}</div>
          <div className="text-lg font-extrabold mt-1">{pnl.net_margin_pct || 0}%</div>
        </div>
        <div className="bg-white p-3 rounded-2xl border border-slate-200">
          <div className="font-semibold text-slate-500">{lang === 'ar' ? 'مرتبات لم تسجل في الفترة' : 'Payroll not recorded'}</div>
          <div className="text-lg font-extrabold mt-1 text-amber-700">{money(pnl.payroll_not_recorded)}</div>
          <div className="text-slate-400">{lang === 'ar' ? 'الصافي بعدها: ' : 'Net after it: '}{money(pnl.net_profit_after_unrecorded_payroll)}</div>
        </div>
        <div className="bg-white p-3 rounded-2xl border border-slate-200">
          <div className="font-semibold text-slate-500">{lang === 'ar' ? 'دفعات الموردين' : 'Supplier payments'}</div>
          <div className="text-lg font-extrabold mt-1">{money(pnl.supplier_payments_out)}</div>
          <div className="text-slate-400">{lang === 'ar' ? 'مش بتتخصم من الربح (التكلفة محسوبة في COGS)' : 'Not deducted from profit (cost is in COGS)'}</div>
        </div>
        <div className="bg-white p-3 rounded-2xl border border-slate-200">
          <div className="font-semibold text-slate-500">{lang === 'ar' ? 'صافي حركة النقدية' : 'Net cash movement'}</div>
          <div className={`text-lg font-extrabold mt-1 ${(pnl.cash_net || 0) >= 0 ? 'text-emerald-700' : 'text-rose-600'}`}>{money(pnl.cash_net)}</div>
        </div>
      </div>

      {(data?.branches || []).length > 0 && (
        <div className="bg-white rounded-2xl border border-slate-200 overflow-hidden">
          <div className="p-4 border-b border-slate-100 font-bold text-sm">{lang === 'ar' ? 'ربح كل فرع' : 'Profit by branch'}</div>
          <table className="w-full text-sm">
            <thead className="bg-slate-50 text-xs text-slate-500">
              <tr>
                <th className="px-4 py-3 text-start">{lang === 'ar' ? 'الفرع' : 'Branch'}</th>
                <th className="px-4 py-3 text-end">{lang === 'ar' ? 'الإيراد' : 'Revenue'}</th>
                <th className="px-4 py-3 text-end">{lang === 'ar' ? 'إجمالي الربح' : 'Gross'}</th>
                <th className="px-4 py-3 text-end">{lang === 'ar' ? 'المصروفات' : 'Expenses'}</th>
                <th className="px-4 py-3 text-end">{lang === 'ar' ? 'الصافي' : 'Net'}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {data.branches.map((b: any) => (
                <tr key={b.branch_id}>
                  <td className="px-4 py-2.5 text-xs font-medium">{pick(b.name_en, b.name_ar)}</td>
                  <td className="px-4 py-2.5 text-end">{money(b.revenue)}</td>
                  <td className="px-4 py-2.5 text-end">{money(b.gross_profit)}</td>
                  <td className="px-4 py-2.5 text-end">{money(b.expenses)}</td>
                  <td className="px-4 py-2.5 text-end font-bold">{money(b.net_profit)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {/* Charts + Add Expense */}
      <div className="grid grid-cols-1 xl:grid-cols-3 gap-6">
        <div className="xl:col-span-2 bg-white rounded-2xl border border-slate-200 p-5">
          <h3 className="font-bold text-slate-900 mb-4">{lang === 'ar' ? 'المبيعات حسب طريقة الدفع' : 'Cash Register Breakdown by Payment Method'}</h3>
          <div className="h-64" dir="ltr">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={data?.payment_methods || []}>
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis dataKey="method" tick={{ fontSize: 12 }} />
                <YAxis tick={{ fontSize: 11 }} />
                <Tooltip />
                <Bar dataKey="amount" fill="#0f766e" radius={[8, 8, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="bg-white rounded-2xl border border-slate-200 p-5">
          <h3 className="font-bold text-slate-900 mb-3 flex items-center gap-2">
            <Plus className="w-4 h-4 text-teal-700" />
            {lang === 'ar' ? 'تسجيل مصروف جديد' : 'Record Operating Expense'}
          </h3>
          <form onSubmit={handleAddExpense} className="space-y-3 text-sm">
            <select value={expForm.branch_id} onChange={(e) => setExpForm({ ...expForm, branch_id: Number(e.target.value) })} className="w-full px-3 py-2 rounded-xl border border-slate-200 bg-white">
              {branches.map((b) => <option key={b.id} value={b.id}>{pick(b.name_en, b.name_ar)}</option>)}
            </select>
            <select value={expForm.category} onChange={(e) => setExpForm({ ...expForm, category: e.target.value })} className="w-full px-3 py-2 rounded-xl border border-slate-200 bg-white">
              <option value="rent">Rent</option>
              <option value="utilities">Utilities & Electricity</option>
              <option value="salaries">Employee Salaries</option>
              <option value="maintenance">Maintenance</option>
              <option value="marketing">Marketing</option>
              <option value="other">Other</option>
            </select>
            <input required placeholder="Description *" value={expForm.description} onChange={(e) => setExpForm({ ...expForm, description: e.target.value })} className="w-full px-3 py-2 rounded-xl border border-slate-200" />
            <div className="grid grid-cols-2 gap-2">
              <input required type="number" step="0.01" min={1} value={expForm.amount} onChange={(e) => setExpForm({ ...expForm, amount: Number(e.target.value) })} className="px-3 py-2 rounded-xl border border-slate-200" />
              <select value={expForm.payment_method} onChange={(e) => setExpForm({ ...expForm, payment_method: e.target.value })} className="px-3 py-2 rounded-xl border border-slate-200 bg-white">
                <option value="cash">Cash</option>
                <option value="bank_transfer">Bank Transfer</option>
                <option value="instapay">InstaPay</option>
              </select>
            </div>
            <button type="submit" className="w-full py-2.5 rounded-xl bg-teal-700 hover:bg-teal-800 text-white text-xs font-bold cursor-pointer">
              {lang === 'ar' ? 'حفظ المصروف' : 'Save Expense'}
            </button>
          </form>
        </div>
      </div>

      {/* Expenses Ledger */}
      <div className="bg-white rounded-2xl border border-slate-200 overflow-x-auto">
        <div className="p-4 border-b border-slate-100 font-bold text-sm">{lang === 'ar' ? 'سجل المصروفات' : 'Expenses Ledger'}</div>
        <table className="w-full text-sm">
          <thead className="bg-slate-50 text-xs text-slate-500 uppercase">
            <tr>
              <th className="px-4 py-3 text-start">Date</th>
              <th className="px-4 py-3 text-start">Branch</th>
              <th className="px-4 py-3 text-start">Category</th>
              <th className="px-4 py-3 text-start">Description</th>
              <th className="px-4 py-3 text-start">Method</th>
              <th className="px-4 py-3 text-end">Amount</th>
              <th className="px-4 py-3"></th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {(data?.expenses || []).map((e: any) => (
              <tr key={e.id}>
                <td className="px-4 py-2.5 text-xs text-slate-500">{e.expense_date}</td>
                <td className="px-4 py-2.5 text-xs">{e.branch_name_en}</td>
                <td className="px-4 py-2.5"><span className="px-2 py-0.5 rounded-full bg-slate-100 text-[11px] font-bold uppercase">{e.category}</span></td>
                <td className="px-4 py-2.5 text-xs font-medium">{e.description}</td>
                <td className="px-4 py-2.5 text-xs uppercase">{e.payment_method}</td>
                <td className="px-4 py-2.5 text-end font-bold text-rose-600">{money(e.amount)}</td>
                <td className="px-4 py-2.5 text-end"><button onClick={() => handleDelete(e.id)} className="text-[11px] font-bold text-rose-600 cursor-pointer">{lang === 'ar' ? 'حذف' : 'Delete'}</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
};
