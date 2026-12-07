import { formatNum } from '@/shared/i18n/i18n';
import { digitsToAscii, parseMoney, countErrorText } from '@/shared/lib/countInput';
import { isOwnerRole } from '@/shared/lib/roles';
import React, { useEffect, useState } from 'react';
import { DialogBox } from '@/shared/ui/DialogBox';
import { LoadError } from '@/shared/ui/LoadError';
import { SkeletonList } from '@/shared/ui/Skeleton';
import { Plus, Clock, X, ShieldCheck, Stethoscope, Pill, Bike, KeyRound, Hash, CalendarOff, Trash2, Pencil, IdCard } from 'lucide-react';
import { apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { formatDate, formatHoursMin, formatTime } from '@/shared/i18n/dateFormat';
import { localIsoDate } from '@/shared/i18n/localDate';
import { useSubmitGuard } from '@/shared/hooks/useSubmitGuard';

const WEEK_DAYS = [
  { en: 'Saturday', ar: 'السبت' },
  { en: 'Sunday', ar: 'الأحد' },
  { en: 'Monday', ar: 'الاثنين' },
  { en: 'Tuesday', ar: 'الثلاثاء' },
  { en: 'Wednesday', ar: 'الأربعاء' },
  { en: 'Thursday', ar: 'الخميس' },
  { en: 'Friday', ar: 'الجمعة' },
];

const SECTIONS: { id: string; roles: string[]; en: string; ar: string; icon: React.ComponentType<{ className?: string }> }[] = [
  { id: 'mgmt', roles: ['admin', 'owner'], en: 'Management', ar: 'الإدارة', icon: ShieldCheck },
  { id: 'pharm', roles: ['pharmacist', 'assistant'], en: 'Pharmacy team', ar: 'فريق الصيدلية', icon: Stethoscope },
  { id: 'delivery', roles: ['delivery'], en: 'Delivery', ar: 'الدليفري', icon: Bike },
];

const ROLE_HINT: Record<string, { en: string; ar: string }> = {
  admin: { en: 'Sees everything, closes the shift and sees the expected cash first.', ar: 'يشوف كل حاجة ويقفل الشفت ويشوف المبلغ المتوقع قبل القفل.' },
  pharmacist: { en: 'Sells, buys, manages stock, can close the shift. No profit, no finance.', ar: 'بيبيع ويشتري ويدير المخزون ويقدر يقفل الشفت. مبيشوفش الربح ولا الماليات.' },
  assistant: { en: 'Sells (also does the cashier work). Purchases only if the owner allows it.', ar: 'بيبيع (وبيقوم بشغل الكاشير). المشتريات بس لو المدير سمح.' },
  delivery: { en: 'Sees only his own working hours.', ar: 'بيشوف ساعات شغله هو بس.' },
};

const CONTRACT_TYPES = [
  { id: '', en: 'Not set', ar: 'غير محدد' },
  { id: 'permanent', en: 'Permanent', ar: 'دائم' },
  { id: 'fixed_term', en: 'Fixed term', ar: 'محدد المدة' },
  { id: 'probation', en: 'Probation', ar: 'تحت التجربة' },
  { id: 'part_time', en: 'Part time', ar: 'دوام جزئي' },
];
const LEAVE_KINDS = [
  { id: 'vacation', en: 'Vacation', ar: 'أجازة' },
  { id: 'sick', en: 'Sick', ar: 'مرضية' },
  { id: 'permission', en: 'Permission', ar: 'إذن' },
  { id: 'unpaid', en: 'Unpaid', ar: 'بدون أجر' },
];

const ROLE_ORDER = ['admin', 'pharmacist', 'assistant', 'delivery'];

// Permission keys the owner can allow or deny per employee (same keys as the backend).
const CAP_KEYS = ['see_profit', 'close_shift', 'see_expected_cash', 'manage_staff', 'view_staff', 'purchases', 'finance'];
// Same page set as the backend's ALL_PAGES (sorted): every page must be offerable here,
// otherwise the owner cannot deny a sensitive page (controlled drugs, payroll, ledger, ...)
// for one employee even though the API accepts and enforces the override.
const PAGE_KEYS = ['advances', 'barcodes', 'branches', 'controlled', 'customers', 'dashboard', 'delivery', 'digest', 'employees', 'expirations', 'finance', 'hours', 'insurance', 'inventory', 'ledger', 'medicines', 'notifications', 'payroll', 'pos', 'recalls', 'reports', 'rota', 'security', 'settings', 'shifts', 'stockledger', 'suppliers', 'transfers'];

export const EmployeesPage: React.FC = () => {
  const { user, lang, t, pick, money, branches, notify } = useApp();
  const guard = useSubmitGuard();
  const ar = lang === 'ar';
  const isAdmin = !!user?.permissions?.manage_staff;
  // Salary, overtime terms, the insured salary, contract terms, the salary history and the two
  // system settings on this page are the owner's alone: the API answers 403 owner_only to any
  // other account, so a manager holding manage_staff sees only what he can actually change.
  const isOwner = isOwnerRole(user?.role);
  // PUT /api/settings is guarded by require_roles(["admin"]), which is_owner does not satisfy: an
  // account carrying the older 'owner' role passes the salary and contract guards but not this one.
  // The two settings toggles below follow the settings guard exactly, not ownership in general.
  const canEditSettings = isOwnerRole(user?.role);
  const resetPin = (u: any) => guard(async () => {
    if (!window.confirm(ar ? `مسح الرقم السري لـ ${u.full_name_ar}؟ هيحتاج يعمل واحد جديد.` : `Clear the PIN of ${u.full_name_en}? They will need to set a new one.`)) return;
    try {
      await apiRequest(`/api/auth/pin/${u.id}`, { method: 'DELETE' });
      notify(ar ? 'تم مسح الرقم السري' : 'PIN cleared');
      load();
    } catch (err: any) {
      notify(err.message, 'error');
    }
  });
  const [users, setUsers] = useState<any[]>([]);
  const [attendance, setAttendance] = useState<any[]>([]);
  const [attTotal, setAttTotal] = useState(0);
  const [attLoadingMore, setAttLoadingMore] = useState(false);
  const [settings, setSettings] = useState<Record<string, string>>({});
  const [modalOpen, setModalOpen] = useState(false);
  const [permUser, setPermUser] = useState<any>(null);
  const [permAllow, setPermAllow] = useState<Set<string>>(new Set());
  const [permDeny, setPermDeny] = useState<Set<string>>(new Set());
  const [form, setForm] = useState({
    username: '',
    password: '',
    full_name_en: '',
    full_name_ar: '',
    email: '',
    phone: '',
    // the least a selling account needs: a form that opens on 'pharmacist' hands out profit and stock powers to
    // whoever fills it in a hurry (issue 1868)
    role: 'assistant',
    branch_id: branches[0]?.id || 1,
    // empty on purpose: a salary typed by the owner, never a figure the form put there. A prefilled 10000 is a real
    // wage that reaches the payroll without anyone deciding it (issue 1868)
    salary: '',
    shift_schedule: 'Morning (09:00 - 17:00)',
    weekly_off: 'Friday',
  });

  const load = async () => {
    const attMeta: { total?: number } = {};
    const [u, att, st] = await Promise.all([
      apiRequest<any[]>('/api/users'),
      apiRequest<any[]>('/api/attendance', {}, attMeta),
      apiRequest<Record<string, string>>('/api/settings'),
    ]);
    setUsers(u);
    setAttendance(att);
    setAttTotal(attMeta.total ?? att.length);
    setSettings(st);
  };

  // the list endpoint pages at 60 rows; the header says how many exist in total
  const loadMoreAtt = async () => {
    setAttLoadingMore(true);
    try {
      const meta: { total?: number } = {};
      const data = await apiRequest<any[]>(`/api/attendance?offset=${attendance.length}`, {}, meta);
      setAttendance((prev) => {
        const seen = new Set(prev.map((a) => a.id));
        return [...prev, ...data.filter((a) => !seen.has(a.id))];
      });
      if (meta.total != null) setAttTotal(meta.total);
    } catch (err: any) {
      notify(err.message, 'error');
    } finally {
      setAttLoadingMore(false);
    }
  };

  const [err, setErr] = useState('');
  const [loading, setLoading] = useState(true);
  const [tick, setTick] = useState(0);
  const retry = () => { setErr(''); setTick((t) => t + 1); };
  useEffect(() => {
    setLoading(true);
    load().then(() => setErr('')).catch((e: any) => setErr(e?.message || (ar ? 'تعذر تحميل البيانات' : 'Could not load the data'))).finally(() => setLoading(false));
  }, [tick]);

  const handleCreate = (e: React.FormEvent) => {
    e.preventDefault();
    return guard(async () => {
      // the API refuses a salary from a non-owner manager, so the field is not sent at all in that case
      const salary = isOwner ? parseMoney(String(form.salary)) : 0;
      if (isOwner && salary == null) {
        notify(ar ? 'المرتب مطلوب — مفيش مرتب افتراضي، والمرتب بيدخل الـpayroll' : 'Salary is required - there is no default, and it reaches the payroll', 'error');
        return;
      }
      if (isOwner && salary < 0) { notify(countErrorText('invalid', pick), 'error'); return; }
      const { salary: _salaryField, ...rest } = form;
      try {
        await apiRequest('/api/users', {
          method: 'POST',
          body: JSON.stringify({ ...rest, branch_id: Number(rest.branch_id), ...(isOwner ? { salary } : {}) }),
        });
        notify(ar ? 'تم إنشاء حساب الموظف' : 'Employee account created');
        setModalOpen(false);
        load();
      } catch (err: any) {
        notify(err.message, 'error');
      }
    });
  };

  const update = (u: any, body: object, msg: string) => {
    return guard(async () => {
      try {
        await apiRequest(`/api/users/${u.id}`, { method: 'PUT', body: JSON.stringify(body) });
        notify(msg);
        load();
      } catch (err: any) {
        notify(err.message, 'error');
      }
    });
  };

  const assistantBuys = (settings.assistant_can_purchase || 'false') === 'true';

  const [empUser, setEmpUser] = useState<any>(null);
  const [empForm, setEmpForm] = useState({ hire_date: '', termination_date: '', contract_type: '', contract_end_date: '', contract_notes: '' });
  const [salaryHist, setSalaryHist] = useState<any[]>([]);
  const [salaryForm, setSalaryForm] = useState({ salary: '', reason: '' });
  const loadSalaryHist = async (id: number) => {
    try {
      setSalaryHist(await apiRequest<any[]>(`/api/users/${id}/salary-history`));
    } catch {
      setSalaryHist([]);
    }
  };
  const saveSalary = () => {
    return guard(async () => {
      if (!empUser || salaryForm.salary === '') return;
      const newSalary = parseMoney(salaryForm.salary);
      if (newSalary == null || newSalary < 0) { notify(countErrorText('invalid', pick), 'error'); return; }
      try {
        await apiRequest(`/api/users/${empUser.id}`, { method: 'PUT', body: JSON.stringify({ salary: newSalary, salary_reason: salaryForm.reason }) });
        notify(ar ? 'تم تسجيل تغيير المرتب' : 'Salary change recorded');
        setSalaryForm({ salary: '', reason: '' });
        loadSalaryHist(empUser.id);
        load();
      } catch (err: any) {
        notify(err.message, 'error');
      }
    });
  };
  const openEmpModal = (u: any) => {
    setEmpUser(u);
    setSalaryForm({ salary: '', reason: '' });
    loadSalaryHist(u.id);
    setEmpForm({ hire_date: u.hire_date || '', termination_date: u.termination_date || '', contract_type: u.contract_type || '', contract_end_date: u.contract_end_date || '', contract_notes: u.contract_notes || '' });
  };
  const saveEmp = (e: React.FormEvent) => {
    e.preventDefault();
    return guard(async () => {
      if (!empUser) return;
      try {
        await apiRequest(`/api/users/${empUser.id}`, {
          method: 'PUT',
          body: JSON.stringify({
            hire_date: empForm.hire_date || null,
            termination_date: empForm.termination_date || null,
            contract_type: empForm.contract_type,
            contract_end_date: empForm.contract_end_date || null,
            contract_notes: empForm.contract_notes,
          }),
        });
        notify(ar ? 'تم حفظ بيانات التعيين والعقد' : 'Employment details saved');
        setEmpUser(null);
        load();
      } catch (err: any) {
        notify(err.message, 'error');
      }
    });
  };
  const [leaveUser, setLeaveUser] = useState<any>(null);
  const [leaves, setLeaves] = useState<any[]>([]);
  const today = localIsoDate();
  const [leaveForm, setLeaveForm] = useState({ date_from: today, date_to: today, kind: 'vacation', hours: '2', note: '' });

  const openLeaveModal = async (u: any) => {
    setLeaveUser(u);
    setLeaves([]);
    setLeaveForm({ date_from: today, date_to: today, kind: 'vacation', hours: '2', note: '' });
    try {
      setLeaves(await apiRequest<any[]>(`/api/leaves?user_id=${u.id}`));
    } catch (err: any) {
      notify(err.message, 'error');
    }
  };

  const addLeave = (e: React.FormEvent) => {
    e.preventDefault();
    return guard(async () => {
      if (!leaveUser) return;
      try {
        const body: any = { ...leaveForm, user_id: leaveUser.id };
        if (body.kind === 'permission') {
          const hours = parseMoney(String(body.hours));
          if (hours == null || hours < 0.5 || hours > 16) { notify(countErrorText('invalid', pick), 'error'); return; }
          body.hours = hours;
        } else delete body.hours;
        await apiRequest('/api/leaves', { method: 'POST', body: JSON.stringify(body) });
        notify(ar ? 'تم تسجيل الإجازة' : 'Leave saved');
        setLeaves(await apiRequest<any[]>(`/api/leaves?user_id=${leaveUser.id}`));
      } catch (err: any) {
        notify(err.message, 'error');
      }
    });
  };

  const [editAtt, setEditAtt] = useState<any>(null);
  const toLocal = (iso: string | null) => (iso ? iso.slice(0, 16) : '');
  const [attForm, setAttForm] = useState({ check_in: '', check_out: '' });

  const openAttEdit = (a: any) => {
    setEditAtt(a);
    setAttForm({ check_in: toLocal(a.check_in), check_out: toLocal(a.check_out) });
  };

  const saveAttEdit = (e: React.FormEvent) => {
    e.preventDefault();
    return guard(async () => {
      if (!editAtt) return;
      try {
        // Only send fields the user actually changed: datetime-local drops the
        // seconds, so resending an untouched value would shift the time (and can
        // make check-in == check-out on same-minute records, which the API rejects).
        // The input holds the pharmacy's wall clock, so send it as typed: the API reads a
        // naive datetime as app-local. Going through new Date(...).toISOString() used the
        // browser's timezone instead, which shifted every correction made from a device set
        // to another timezone (and on a UTC browser could push the time into the future).
        const body: any = {};
        if (attForm.check_in && attForm.check_in !== toLocal(editAtt.check_in)) body.check_in = attForm.check_in;
        if (attForm.check_out && attForm.check_out !== toLocal(editAtt.check_out)) body.check_out = attForm.check_out;
        if (Object.keys(body).length > 0) {
          await apiRequest(`/api/attendance/${editAtt.id}`, { method: 'PUT', body: JSON.stringify(body) });
        }
        notify(ar ? 'تم تصحيح الحضور' : 'Attendance corrected');
        setEditAtt(null);
        load();
      } catch (err: any) {
        notify(err.message, 'error');
      }
    });
  };

  const removeLeave = async (id: number) => {
    return guard(async () => {
      try {
        await apiRequest(`/api/leaves/${id}`, { method: 'DELETE' });
        notify(ar ? 'تم مسح الإجازة' : 'Leave removed');
        if (leaveUser) setLeaves(await apiRequest<any[]>(`/api/leaves?user_id=${leaveUser.id}`));
      } catch (err: any) {
        notify(err.message, 'error');
      }
    });
  };

  const openPermModal = (u: any) => {
    setPermUser(u);
    setPermAllow(new Set(u.perm_allow || []));
    setPermDeny(new Set(u.perm_deny || []));
  };

  const setPermState = (key: string, state: 'default' | 'allow' | 'deny') => {
    const allow = new Set(permAllow);
    const deny = new Set(permDeny);
    allow.delete(key);
    deny.delete(key);
    if (state === 'allow') allow.add(key);
    if (state === 'deny') deny.add(key);
    setPermAllow(allow);
    setPermDeny(deny);
  };

  const savePerms = () => {
    return guard(async () => {
      if (!permUser) return;
      try {
        await apiRequest(`/api/users/${permUser.id}/permissions`, {
          method: 'PUT',
          body: JSON.stringify({ allow: [...permAllow], deny: [...permDeny] }),
        });
        notify(t('permSaved'));
        setPermUser(null);
        load();
      } catch (err: any) {
        notify(err.message, 'error');
      }
    });
  };

  const permRow = (key: string, label: string) => {
    const state = permDeny.has(key) ? 'deny' : permAllow.has(key) ? 'allow' : 'default';
    return (
      <div key={key} className="flex items-center justify-between gap-3 py-1.5">
        <span className="text-xs font-semibold text-slate-700">{label}</span>
        <div className="inline-flex rounded-lg bg-slate-100 p-0.5 shrink-0">
          {(['default', 'allow', 'deny'] as const).map((s) => (
            <button
              key={s}
              type="button"
              onClick={() => setPermState(key, s)}
              className={`px-2.5 py-1 rounded-md text-[11px] font-bold transition cursor-pointer ${
                state === s
                  ? s === 'allow'
                    ? 'bg-emerald-600 text-white'
                    : s === 'deny'
                      ? 'bg-rose-600 text-white'
                      : 'bg-white text-slate-800 shadow-sm'
                  : 'text-slate-500 hover:text-slate-800'
              }`}
            >
              {t(`perm${s[0].toUpperCase()}${s.slice(1)}`)}
            </button>
          ))}
        </div>
      </div>
    );
  };
  const autoCheckout = (settings.attendance_auto_checkout || 'false') === 'true';
  const toggleAutoCheckout = async () => {
    return guard(async () => {
      try {
        await apiRequest('/api/settings', { method: 'PUT', body: JSON.stringify({ settings: { attendance_auto_checkout: autoCheckout ? 'false' : 'true' } }) });
        notify(ar ? 'تم حفظ الإعداد' : 'Setting saved');
        load();
      } catch (err: any) {
        notify(err.message, 'error');
      }
    });
  };

  const toggleAssistantBuys = async () => {
    return guard(async () => {
      try {
        await apiRequest('/api/settings', { method: 'PUT', body: JSON.stringify({ settings: { assistant_can_purchase: assistantBuys ? 'false' : 'true' } }) });
        load();
      } catch (err: any) {
        notify(err.message, 'error');
      }
    });
  };

  const roleSelect = (u: any) =>
    isAdmin && u.id !== user?.id ? (
      <select
        aria-label={`${ar ? 'وظيفة' : 'Role for'} ${u.full_name_en}`}
        value={u.role}
        onChange={(e) => update(u, { role: e.target.value }, ar ? 'تم تغيير الوظيفة' : 'Role changed')}
        className="max-lg:min-h-[44px] px-2 py-1 min-h-10 rounded-lg border border-slate-200 bg-white text-xs font-bold text-teal-800"
      >
        {(isOwner ? ROLE_ORDER : ROLE_ORDER.filter((r) => r !== 'admin')).map((r) => <option key={r} value={r}>{t(`role_${r}`)}</option>)}
      </select>
    ) : (
      <span className="inline-block whitespace-nowrap px-2 py-0.5 rounded-full bg-teal-50 text-teal-800 text-xs font-bold">{t(`role_${u.role}`)}</span>
    );

  return (
    <div className="space-y-6">
      {err && <LoadError onRetry={retry} />}
      {!err && loading && <SkeletonList label={ar ? 'جاري تحميل فريق العمل' : 'Loading staff'} />}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 className="font-bold text-slate-900">{ar ? 'فريق العمل والصلاحيات' : 'Employees & Role-Based Access'}</h3>
          <p className="text-xs text-slate-500">{ar ? 'الموظفين مقسمين حسب الوظيفة، وكل وظيفة ليها صلاحيات محددة' : 'Staff grouped by role. Each role has its own limits.'}</p>
        </div>
        {isAdmin && (
          <button onClick={() => setModalOpen(true)} className="inline-flex items-center gap-1.5 px-4 py-2 max-lg:min-h-[44px] rounded-xl bg-teal-700 hover:bg-teal-800 text-white text-xs font-bold cursor-pointer whitespace-nowrap shrink-0">
            <Plus className="w-4 h-4" />
            {ar ? 'إضافة موظف' : 'Add Employee'}
          </button>
        )}
      </div>

      {SECTIONS.map((sec) => {
        const list = users.filter((u) => sec.roles.includes(u.role));
        const Icon = sec.icon;
        return (
          <div key={sec.id} className="bg-white rounded-2xl border border-slate-200 overflow-x-auto">
            <div className="p-3 border-b border-slate-100 flex items-center gap-2 font-bold text-sm">
              <Icon className="w-4 h-4 text-teal-700" />
              {ar ? sec.ar : sec.en}
              <span className="text-xs font-normal text-slate-400">({formatNum(list.length, ar ? 'ar' : 'en')})</span>
            </div>
            {list.length === 0 ? (
              <div className="p-4 text-xs text-slate-500">{ar ? 'لا يوجد موظفون حتى الآن' : 'No employees yet'}</div>
            ) : (
              <table className="w-full text-sm max-lg:block">
                <tbody className="divide-y divide-slate-100 max-lg:block">
                  {list.map((u) => (
                    <tr key={u.id} className="hover:bg-slate-50 max-lg:flex max-lg:flex-col max-lg:gap-2 max-lg:p-3">
                      <td className="px-3 py-2.5 max-lg:block max-lg:p-0">
                        <div className="font-bold text-slate-900 whitespace-nowrap">{pick(u.full_name_en, u.full_name_ar)}</div>
                        <div className="text-[11px] font-mono text-slate-500 whitespace-nowrap"><bdi dir="ltr">@{u.username}</bdi> • <bdi dir="ltr">{u.phone}</bdi></div>
                      </td>
                      <td className="px-3 py-2.5 max-lg:block max-lg:p-0">
                        {roleSelect(u)}
                        <div className="text-[11px] text-slate-500 mt-0.5 whitespace-nowrap">{pick(u.branch_name_en, u.branch_name_ar)}</div>
                        {u.needs_branch && (
                          <div className="mt-1 inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-amber-100 text-amber-800 text-[11px] font-bold">
                            ⚠ {ar ? 'بدون فرع - اربطه بفرع' : 'No branch - assign one'}
                          </div>
                        )}
                      </td>
                      <td className="px-3 py-2.5 text-xs text-slate-600 max-lg:block max-lg:p-0">
                        <div className="whitespace-nowrap text-[11px]">{u.shift_schedule}</div>
                        <select
                          value={u.weekly_off || 'Friday'}
                          disabled={!isAdmin}
                          onChange={(e) => update(u, { weekly_off: e.target.value }, ar ? 'تم تحديث الإجازة' : 'Day off updated')}
                          title={ar ? 'الإجازة الأسبوعية' : 'Weekly day off'}
                          aria-label={`${ar ? 'الإجازة الأسبوعية' : 'Weekly day off'} ${u.username}`}
                          className="max-lg:min-h-[44px] mt-0.5 px-1.5 py-0.5 min-h-9 rounded-lg border border-slate-200 bg-white text-[11px] disabled:opacity-70"
                        >
                          {WEEK_DAYS.map((d) => <option key={d.en} value={d.en}>{ar ? `الإجازة: ${d.ar}` : `Off: ${d.en}`}</option>)}
                        </select>
                      </td>
                      {isOwner && (
                        <td className="px-3 py-2.5 text-end text-xs font-semibold max-lg:block max-lg:p-0 max-lg:text-start">
                          <div className="whitespace-nowrap tabular-nums">{money(u.salary)}</div>
                          <div className="flex flex-wrap items-center justify-end gap-1 mt-1 font-normal max-lg:justify-start">
                            <input
                              type="text" inputMode="numeric"
                              aria-label={`${ar ? 'حد الساعات قبل الإضافي' : 'Overtime limit'} ${u.username}`}
                              defaultValue={u.overtime_limit_hours ?? ''}
                              placeholder={ar ? 'حد الإضافي' : 'OT limit'}
                              title={ar ? 'حد الساعات الشهري قبل احتساب الإضافي' : 'Monthly hours before overtime counts'}
                              onBlur={(e) => {
                                const raw = digitsToAscii(e.target.value.trim());
                                if (raw !== '' && !/^\d+$/.test(raw)) { e.target.value = String(u.overtime_limit_hours ?? ''); notify(countErrorText('invalid', pick), 'error'); return; }
                                const v = raw === '' ? null : Number(raw);
                                if (v !== (u.overtime_limit_hours ?? null)) update(u, { overtime_limit_hours: v }, ar ? 'تم تحديث حد الإضافي' : 'Overtime limit updated');
                              }}
                              className="w-20 px-1.5 py-0.5 max-lg:min-h-[44px] rounded-lg border border-slate-200 text-[11px]"
                            />
                            <input
                              type="text" inputMode="decimal"
                              aria-label={`${ar ? 'مضاعف الإضافي' : 'Overtime multiplier'} ${u.username}`}
                              defaultValue={u.overtime_multiplier ?? ''}
                              placeholder={ar ? 'المضاعف' : 'OT mult'}
                              title={ar ? 'مضاعف ساعة الإضافي (فاضي = الافتراضي نهاري/ليلي)' : 'Overtime multiplier (empty = day/night default)'}
                              onBlur={(e) => {
                                const raw = digitsToAscii(e.target.value.trim());
                                if (raw !== '' && !/^\d+(\.\d+)?$/.test(raw)) { e.target.value = String(u.overtime_multiplier ?? ''); notify(countErrorText('invalid', pick), 'error'); return; }
                                const v = raw === '' ? null : Number(raw);
                                if (v !== (u.overtime_multiplier ?? null)) update(u, { overtime_multiplier: v }, ar ? 'تم تحديث مضاعف الإضافي' : 'Overtime multiplier updated');
                              }}
                              className="w-20 px-1.5 py-0.5 max-lg:min-h-[44px] rounded-lg border border-slate-200 text-[11px]"
                            />
                            <input
                              type="text" inputMode="decimal"
                              aria-label={`${ar ? 'المرتب التأميني' : 'Insured salary'} ${u.username}`}
                              defaultValue={u.insured_salary ?? ''}
                              placeholder={ar ? 'التأميني' : 'Insured'}
                              title={ar ? 'المرتب الذي تُحسب عليه التأمينات (فاضي = المرتب الفعلي، صفر = بلا تأمينات)' : 'Salary social insurance is charged on (empty = actual salary, 0 = no insurance)'}
                              onBlur={(e) => {
                                const raw = digitsToAscii(e.target.value.trim());
                                if (raw !== '' && !/^\d+(\.\d+)?$/.test(raw)) { e.target.value = String(u.insured_salary ?? ''); notify(countErrorText('invalid', pick), 'error'); return; }
                                const v = raw === '' ? null : Number(raw);
                                if (v !== (u.insured_salary ?? null)) update(u, { insured_salary: v }, ar ? 'تم تحديث المرتب التأميني' : 'Insured salary updated');
                              }}
                              className="w-20 px-1.5 py-0.5 max-lg:min-h-[44px] rounded-lg border border-slate-200 text-[11px]"
                            />
                            <input
                              type="text" inputMode="decimal"
                              aria-label={`${ar ? 'نسبة تأمينات الشركة' : 'Employer insurance %'} ${u.username}`}
                              defaultValue={u.insurance_employer_pct ?? ''}
                              placeholder={ar ? 'حصة الشركة %' : 'Employer %'}
                              title={ar ? 'نسبة حصة الشركة في التأمينات لهذا الموظف (فاضي = نسبة الإعدادات، صفر = بلا استحقاق)' : "This employee's employer-share insurance percentage (empty = the setting, 0 = no accrual)"}
                              onBlur={(e) => {
                                const raw = digitsToAscii(e.target.value.trim());
                                if (raw !== '' && !/^\d+(\.\d+)?$/.test(raw)) { e.target.value = String(u.insurance_employer_pct ?? ''); notify(countErrorText('invalid', pick), 'error'); return; }
                                const v = raw === '' ? null : Number(raw);
                                if (v !== null && v > 100) { e.target.value = String(u.insurance_employer_pct ?? ''); notify(countErrorText('invalid', pick), 'error'); return; }
                                if (v !== (u.insurance_employer_pct ?? null)) update(u, { insurance_employer_pct: v }, ar ? 'تم تحديث نسبة تأمينات الشركة' : 'Employer insurance percentage updated');
                              }}
                              className="w-20 px-1.5 py-0.5 max-lg:min-h-[44px] rounded-lg border border-slate-200 text-[11px]"
                            />
                            <input
                              type="text" inputMode="decimal"
                              aria-label={`${ar ? 'البدل' : 'Allowance'} ${u.username}`}
                              defaultValue={u.allowance ?? ''}
                              placeholder={ar ? 'البدل' : 'Allowance'}
                              title={ar ? 'بدل شهري ثابت: جزء من الإجمالي ولا يُخصم' : 'Fixed monthly allowance: part of gross, never deducted'}
                              onBlur={(e) => {
                                const raw = digitsToAscii(e.target.value.trim());
                                if (raw !== '' && !/^\d+(\.\d+)?$/.test(raw)) { e.target.value = String(u.allowance ?? ''); notify(countErrorText('invalid', pick), 'error'); return; }
                                const v = raw === '' ? 0 : Number(raw);
                                if (v !== (u.allowance ?? 0)) update(u, { allowance: v }, ar ? 'تم تحديث البدل' : 'Allowance updated');
                              }}
                              className="w-20 px-1.5 py-0.5 max-lg:min-h-[44px] rounded-lg border border-slate-200 text-[11px]"
                            />
                          </div>
                        </td>
                      )}
                      <td className="px-3 py-2.5 text-center max-lg:block max-lg:p-0">
                        <div className="flex flex-wrap items-center justify-center gap-1 max-lg:justify-start">
                          <button
                            disabled={!isAdmin || u.id === user?.id}
                            onClick={() => update(u, { is_active: !u.is_active }, u.is_active ? 'Deactivated' : 'Activated')}
                            className={`max-lg:min-h-[44px] px-2.5 py-1 min-h-10 rounded-full text-[11px] font-bold cursor-pointer disabled:cursor-default ${u.is_active ? 'bg-emerald-100 text-emerald-800' : 'bg-rose-100 text-rose-700'}`}
                          >
                            {u.is_active ? (ar ? 'شغال' : 'Active') : ar ? 'موقوف' : 'Disabled'}
                          </button>
                          {isOwner && (
                            <button
                              onClick={() => openEmpModal(u)}
                              title={ar ? 'التعيين والعقد' : 'Employment & contract'}
                              aria-label={`${ar ? 'التعيين والعقد' : 'Employment & contract'} ${u.username}`}
                              className="max-lg:min-h-[44px] max-lg:min-w-[44px] p-1.5 min-w-10 min-h-10 inline-flex items-center justify-center rounded-lg border border-slate-200 text-slate-400 hover:text-teal-700 hover:border-teal-300 cursor-pointer"
                            >
                              <IdCard className="w-3.5 h-3.5" />
                            </button>
                          )}
                          {isAdmin && u.id !== user?.id && (
                            <button
                              onClick={() => openLeaveModal(u)}
                              title={ar ? 'الإجازات' : 'Leave'}
                              aria-label={`${ar ? 'الإجازات' : 'Leave'} ${u.username}`}
                              className="max-lg:min-h-[44px] max-lg:min-w-[44px] p-1.5 min-w-10 min-h-10 inline-flex items-center justify-center rounded-lg border border-slate-200 text-slate-400 hover:text-teal-700 hover:border-teal-300 cursor-pointer"
                            >
                              <CalendarOff className="w-3.5 h-3.5" />
                            </button>
                          )}
                          {isOwner && u.id !== user?.id && u.has_pin && (
                            <button
                              onClick={() => resetPin(u)}
                              title={ar ? 'مسح الرقم السري (PIN)' : 'Clear PIN'}
                              aria-label={`${ar ? 'مسح الرقم السري' : 'Clear PIN'} ${u.username}`}
                              className="max-lg:min-h-[44px] max-lg:min-w-[44px] p-1.5 min-w-10 min-h-10 inline-flex items-center justify-center rounded-lg border border-slate-200 text-slate-400 hover:text-rose-600 hover:border-rose-300 cursor-pointer"
                            >
                              <Hash className="w-3.5 h-3.5" />
                            </button>
                          )}
                          {isAdmin && u.id !== user?.id && (
                            <button
                              onClick={() => openPermModal(u)}
                              title={t('customPermissions')}
                              aria-label={`${t('customPermissions')} ${u.username}`}
                              className={`p-1.5 min-w-10 min-h-10 inline-flex items-center justify-center rounded-lg border cursor-pointer ${(u.perm_allow?.length || u.perm_deny?.length) ? 'border-teal-300 bg-teal-50 text-teal-700' : 'border-slate-200 text-slate-400 hover:text-teal-700 hover:border-teal-300'}`}
                            >
                              <KeyRound className="w-3.5 h-3.5" />
                            </button>
                          )}
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        );
      })}

      {isAdmin && (
        <div className="bg-white rounded-2xl border border-slate-200 p-4 space-y-3">
          <div className="font-bold text-sm flex items-center gap-2"><Pill className="w-4 h-4 text-teal-700" />{ar ? 'صلاحيات الوظائف' : 'What each role can do'}</div>
          <ul className="grid md:grid-cols-2 gap-x-6 gap-y-1.5 text-xs">
            {ROLE_ORDER.map((r) => (
              <li key={r}><span className="font-bold text-slate-800">{t(`role_${r}`)}:</span> <span className="text-slate-500">{ar ? ROLE_HINT[r].ar : ROLE_HINT[r].en}</span></li>
            ))}
          </ul>
          {canEditSettings && (
            <label className="flex items-center gap-2 text-xs font-semibold cursor-pointer pt-1">
              <input type="checkbox" checked={assistantBuys} onChange={toggleAssistantBuys} />
              {ar ? 'اسمح لمساعد الصيدلي بالمشتريات' : 'Allow the pharmacist assistant to handle purchases'}
            </label>
          )}
        </div>
      )}

      <div className="bg-white rounded-2xl border border-slate-200 overflow-x-auto">
        <div className="p-4 border-b border-slate-100 flex items-center gap-2 font-bold text-sm">
          <Clock className="w-4 h-4 text-teal-700" />
          {ar ? 'الحضور والانصراف وساعات العمل' : 'Attendance & working hours'}
          {canEditSettings && (
            <label className="ms-auto flex items-center gap-2 text-xs font-semibold cursor-pointer" title={ar ? 'أي يوم مفتوح بيتقفل تلقائيًا في نهاية الشفت، وبييجيك إشعار' : 'Any forgotten open day closes automatically at shift end, and you get a notification'}>
              <input type="checkbox" checked={autoCheckout} onChange={toggleAutoCheckout} />
              {ar ? 'قفل الانصراف التلقائي' : 'Automatic check-out'}
            </label>
          )}
        </div>
        <table className="w-full text-sm">
          <thead className="bg-slate-50 text-xs text-slate-500">
            <tr>
              <th className="px-4 py-2.5 text-start">{ar ? 'الموظف' : 'Employee'}</th>
              <th className="px-4 py-2.5 text-start">{ar ? 'اليوم' : 'Date'}</th>
              <th className="px-4 py-2.5 text-start">{ar ? 'حضور' : 'In'}</th>
              <th className="px-4 py-2.5 text-start">{ar ? 'انصراف' : 'Out'}</th>
              <th className="px-4 py-2.5 text-end">{ar ? 'الساعات' : 'Hours'}</th>
              {isAdmin && <th className="px-4 py-2.5 text-end">{ar ? 'تصحيح' : 'Fix'}</th>}
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100 text-xs">
            {attendance.map((a) => (
              <tr key={a.id}>
                <td className="px-4 py-2.5 font-semibold">{pick(a.user_name_en, a.user_name_ar)} <span className="text-slate-400 font-normal">{t(`role_${a.role}`)}</span></td>
                <td className="px-4 py-2.5 whitespace-nowrap">{formatDate(a.work_date, ar ? 'ar' : 'en')}</td>
                <td className="px-4 py-2.5 font-mono whitespace-nowrap">{formatTime(a.check_in, lang)}</td>
                <td className="px-4 py-2.5 font-mono whitespace-nowrap">{a.open ? (ar ? 'شغال الآن' : 'Working now') : formatTime(a.check_out, lang)}</td>
                <td className="px-4 py-2.5 text-end font-bold whitespace-nowrap">{formatHoursMin(a.hours, lang)}</td>
                {isAdmin && (
                  <td className="px-4 py-2.5 text-end">
                    <button onClick={() => openAttEdit(a)} title={ar ? 'تصحيح المواعيد' : 'Correct times'} className="max-lg:min-h-[44px] max-lg:min-w-[44px] p-1.5 min-w-10 min-h-10 inline-flex items-center justify-center rounded-lg border border-slate-200 text-slate-400 hover:text-teal-700 hover:border-teal-300 cursor-pointer">
                      <Pencil className="w-3.5 h-3.5" />
                    </button>
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
        {attendance.length > 0 && (
          <div className="flex items-center justify-between gap-3 px-4 py-3 border-t border-slate-100 text-xs text-slate-500">
            <span>{ar ? `عرض ${formatNum(attendance.length, lang)} من ${formatNum(Math.max(attTotal, attendance.length), lang)}` : `Showing ${attendance.length} of ${Math.max(attTotal, attendance.length)}`}</span>
            {attendance.length < attTotal && (
              <button type="button" onClick={loadMoreAtt} disabled={attLoadingMore} className="rounded-xl bg-emerald-600 px-4 py-2 font-semibold text-white hover:bg-emerald-700 disabled:opacity-60 cursor-pointer">
                {attLoadingMore ? (ar ? 'جاري التحميل...' : 'Loading...') : (ar ? 'عرض المزيد' : 'Load more')}
              </button>
            )}
          </div>
        )}
      </div>

      {editAtt && (
        <div className="fixed inset-0 bg-slate-900/50 z-50 flex items-center justify-center p-4">
          <DialogBox onClose={() => setEditAtt(null)} labelledBy="emp-dlg-1" className="bg-white rounded-3xl w-full max-w-sm p-6 shadow-2xl">
            <div className="flex justify-between items-center mb-1">
              <h3 id="emp-dlg-1" className="font-bold">{ar ? 'تصحيح حضور' : 'Correct attendance'} — {pick(editAtt.user_name_en, editAtt.user_name_ar)}</h3>
              <button type="button" aria-label={ar ? 'إغلاق' : 'Close'} onClick={() => setEditAtt(null)}><X className="w-5 h-5" /></button>
            </div>
            <p className="text-[11px] text-slate-500 mb-3">{formatDate(editAtt.work_date, ar ? 'ar' : 'en')} • {ar ? 'كل تصحيح بيتسجل في سجل المراجعة' : 'Every correction is written to the audit log'}</p>
            <form onSubmit={saveAttEdit} className="space-y-3 text-sm">
              <label className="block text-xs font-bold text-slate-600">{ar ? 'حضور' : 'Check-in'}
                <input type="datetime-local" required value={attForm.check_in} onChange={(e) => setAttForm({ ...attForm, check_in: e.target.value })} className="mt-1 w-full px-3 py-2 max-lg:min-h-[44px] rounded-xl border border-slate-200" />
              </label>
              <label className="block text-xs font-bold text-slate-600">{ar ? 'انصراف' : 'Check-out'}
                <input type="datetime-local" value={attForm.check_out} onChange={(e) => setAttForm({ ...attForm, check_out: e.target.value })} className="mt-1 w-full px-3 py-2 max-lg:min-h-[44px] rounded-xl border border-slate-200" />
              </label>
              <div className="flex justify-end gap-2 pt-1">
                <button type="button" onClick={() => setEditAtt(null)} className="px-4 py-2 max-lg:min-h-[44px] rounded-xl border border-slate-200 text-xs font-bold">{ar ? 'إلغاء' : 'Cancel'}</button>
                <button type="submit" className="px-5 py-2 max-lg:min-h-[44px] rounded-xl bg-teal-700 text-white text-xs font-bold">{ar ? 'حفظ' : 'Save'}</button>
              </div>
            </form>
          </DialogBox>
        </div>
      )}

      {empUser && (
        <div className="fixed inset-0 bg-slate-900/50 z-50 flex items-center justify-center p-4">
          <DialogBox onClose={() => setEmpUser(null)} labelledBy="emp-dlg-3" className="bg-white rounded-3xl w-full max-w-md p-6 shadow-2xl max-h-[85vh] overflow-y-auto">
            <div className="flex justify-between items-center mb-3">
              <h3 id="emp-dlg-3" className="font-bold flex items-center gap-2">
                <IdCard className="w-4 h-4 text-teal-700" />
                {ar ? 'التعيين والعقد' : 'Employment & contract'} — {pick(empUser.full_name_en, empUser.full_name_ar)}
              </h3>
              <button type="button" aria-label={ar ? 'إغلاق' : 'Close'} onClick={() => setEmpUser(null)}><X className="w-5 h-5" /></button>
            </div>
            <form onSubmit={saveEmp} className="grid grid-cols-2 gap-3 text-sm">
              <label className="text-xs text-slate-600">{ar ? 'تاريخ التعيين' : 'Hire date'}
                <input type="date" value={empForm.hire_date} onChange={(e) => setEmpForm({ ...empForm, hire_date: e.target.value })} className="mt-1 w-full px-3 py-2 max-lg:min-h-[44px] rounded-xl border border-slate-200" />
              </label>
              <label className="text-xs text-slate-600">{ar ? 'تاريخ إنهاء الخدمة' : 'Termination date'}
                <input type="date" value={empForm.termination_date} onChange={(e) => setEmpForm({ ...empForm, termination_date: e.target.value })} className="mt-1 w-full px-3 py-2 max-lg:min-h-[44px] rounded-xl border border-slate-200" />
              </label>
              <label className="text-xs text-slate-600">{ar ? 'نوع العقد' : 'Contract type'}
                <select value={empForm.contract_type} onChange={(e) => setEmpForm({ ...empForm, contract_type: e.target.value })} className="mt-1 w-full px-3 py-2 max-lg:min-h-[44px] rounded-xl border border-slate-200 bg-white">
                  {CONTRACT_TYPES.map((c) => <option key={c.id} value={c.id}>{ar ? c.ar : c.en}</option>)}
                </select>
              </label>
              <label className="text-xs text-slate-600">{ar ? 'تاريخ انتهاء العقد' : 'Contract end date'}
                <input type="date" value={empForm.contract_end_date} onChange={(e) => setEmpForm({ ...empForm, contract_end_date: e.target.value })} className="mt-1 w-full px-3 py-2 max-lg:min-h-[44px] rounded-xl border border-slate-200" />
              </label>
              <label className="col-span-2 text-xs text-slate-600">{ar ? 'ملاحظات العقد' : 'Contract notes'}
                <input maxLength={500} value={empForm.contract_notes} onChange={(e) => setEmpForm({ ...empForm, contract_notes: e.target.value })} className="mt-1 w-full px-3 py-2 max-lg:min-h-[44px] rounded-xl border border-slate-200" />
              </label>
              <button type="submit" className="col-span-2 py-2 max-lg:min-h-[44px] rounded-xl bg-teal-700 text-white text-xs font-bold cursor-pointer">{ar ? 'حفظ' : 'Save'}</button>
            </form>
            <div className="mt-5 pt-4 border-t border-slate-100">
              <h4 className="font-bold text-sm mb-2">{ar ? 'تاريخ المرتب (للمالك فقط)' : 'Salary history (owner only)'}</h4>
              <div className="grid grid-cols-[1fr_1fr_auto] gap-2 mb-3 text-sm">
                <input max={100000000} inputMode="decimal" type="text" aria-label={ar ? 'المرتب الجديد' : 'New salary'} placeholder={ar ? 'المرتب الجديد' : 'New salary'} value={salaryForm.salary} onChange={(e) => setSalaryForm({ ...salaryForm, salary: e.target.value })} className="max-lg:min-h-[44px] px-3 py-2 rounded-xl border border-slate-200" />
                <input maxLength={255} aria-label={ar ? 'السبب' : 'Reason'} placeholder={ar ? 'السبب' : 'Reason'} value={salaryForm.reason} onChange={(e) => setSalaryForm({ ...salaryForm, reason: e.target.value })} className="max-lg:min-h-[44px] px-3 py-2 rounded-xl border border-slate-200" />
                <button type="button" onClick={saveSalary} className="max-lg:min-h-[44px] px-3 py-2 rounded-xl bg-teal-700 text-white text-xs font-bold cursor-pointer">{ar ? 'تسجيل' : 'Record'}</button>
              </div>
              {salaryHist.length === 0 ? (
                <div className="text-xs text-slate-500">{ar ? 'لا توجد تغييرات مسجلة' : 'No changes recorded'}</div>
              ) : (
                <ul className="text-xs divide-y divide-slate-100">
                  {salaryHist.map((h) => (
                    <li key={h.id} className="py-1.5 flex justify-between gap-2">
                      <span>{h.old_salary == null ? money(h.new_salary) : `${money(h.old_salary)} ← ${money(h.new_salary)}`}{h.reason ? ` • ${h.reason}` : ''}</span>
                      <span className="text-slate-400 whitespace-nowrap">{(h.changed_at || '').slice(0, 10)} • {h.changed_by}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </DialogBox>
        </div>
      )}
      {leaveUser && (
        <div className="fixed inset-0 bg-slate-900/50 z-50 flex items-center justify-center p-4">
          <DialogBox onClose={() => setLeaveUser(null)} labelledBy="emp-dlg-2" className="bg-white rounded-3xl w-full max-w-md p-6 shadow-2xl max-h-[85vh] overflow-y-auto">
            <div className="flex justify-between items-center mb-1">
              <h3 id="emp-dlg-2" className="font-bold flex items-center gap-2">
                <CalendarOff className="w-4 h-4 text-teal-700" />
                {ar ? 'الإجازات' : 'Leave'} — {pick(leaveUser.full_name_en, leaveUser.full_name_ar)}
              </h3>
              <button type="button" aria-label={ar ? 'إغلاق' : 'Close'} onClick={() => setLeaveUser(null)}><X className="w-5 h-5" /></button>
            </div>
            <p className="text-[11px] text-slate-500 mb-3">{ar ? 'يوم الإجازة المعتمد مش بيتحسب غياب في التقرير' : 'An approved leave day is not counted as absence in the report'}</p>
            <form onSubmit={addLeave} className="grid grid-cols-2 gap-2 text-sm mb-4">
              <input type="date" required aria-label={ar ? 'من يوم' : 'From date'} value={leaveForm.date_from} onChange={(e) => setLeaveForm({ ...leaveForm, date_from: e.target.value })} className="px-3 py-2 max-lg:min-h-[44px] rounded-xl border border-slate-200" />
              <input type="date" required min={leaveForm.date_from} aria-label={ar ? 'إلى يوم' : 'To date'} value={leaveForm.date_to} onChange={(e) => setLeaveForm({ ...leaveForm, date_to: e.target.value })} className="px-3 py-2 max-lg:min-h-[44px] rounded-xl border border-slate-200" />
              <select aria-label={ar ? 'نوع الإجازة' : 'Leave type'} value={leaveForm.kind} onChange={(e) => setLeaveForm({ ...leaveForm, kind: e.target.value, date_to: e.target.value === 'permission' ? leaveForm.date_from : leaveForm.date_to })} className="px-3 py-2 max-lg:min-h-[44px] rounded-xl border border-slate-200 bg-white">
                {LEAVE_KINDS.map((k) => <option key={k.id} value={k.id}>{ar ? k.ar : k.en}</option>)}
              </select>
              {leaveForm.kind === 'permission' ? (
                <div className="flex items-center gap-1.5">
                  <input type="text" inputMode="decimal" required aria-label={ar ? 'عدد الساعات' : 'Hours'} value={leaveForm.hours} onChange={(e) => setLeaveForm({ ...leaveForm, hours: e.target.value })} className="w-full px-3 py-2 max-lg:min-h-[44px] rounded-xl border border-slate-200" />
                  <span className="text-[11px] text-slate-500 shrink-0">{ar ? 'ساعة' : 'hrs'}</span>
                </div>
              ) : (
                <input maxLength={255} aria-label={ar ? 'ملاحظة' : 'Note'} placeholder={ar ? 'ملاحظة' : 'Note'} value={leaveForm.note} onChange={(e) => setLeaveForm({ ...leaveForm, note: e.target.value })} className="max-lg:min-h-[44px] px-3 py-2 rounded-xl border border-slate-200" />
              )}
              <button type="submit" className="col-span-2 py-2 max-lg:min-h-[44px] rounded-xl bg-teal-700 text-white text-xs font-bold cursor-pointer">{ar ? 'تسجيل إجازة' : 'Add leave'}</button>
            </form>
            <div className="divide-y divide-slate-100">
              {leaves.map((l) => (
                <div key={l.id} className="flex items-center justify-between py-2 text-xs">
                  <div>
                    <span className="font-bold">{formatDate(l.date_from, ar ? 'ar' : 'en')}{l.date_to !== l.date_from ? ` → ${formatDate(l.date_to, ar ? 'ar' : 'en')}` : ''}</span>
                    <span className="text-slate-500"> ({formatNum(l.days, ar ? 'ar' : 'en', 2)} {ar ? 'يوم' : 'd'})</span>
                    <span className="ms-2 px-1.5 py-0.5 rounded bg-slate-100 font-semibold">{(() => { const k = LEAVE_KINDS.find((x) => x.id === l.kind); return k ? (ar ? k.ar : k.en) : l.kind; })()}</span>
                    {l.kind === 'permission' && l.hours && <span className="ms-1 text-slate-500">({formatNum(l.hours, ar ? 'ar' : 'en', 2)}{ar ? ' ساعة' : 'h'})</span>}
                    {l.note && <div className="text-slate-400 mt-0.5">{l.note}</div>}
                  </div>
                  <button onClick={() => removeLeave(l.id)} title={ar ? 'مسح' : 'Remove'} className="max-lg:min-h-[44px] max-lg:min-w-[44px] p-1.5 min-w-10 min-h-10 inline-flex items-center justify-center rounded-lg text-slate-400 hover:text-rose-600 cursor-pointer"><Trash2 className="w-3.5 h-3.5" /></button>
                </div>
              ))}
              {leaves.length === 0 && <div className="py-4 text-center text-xs text-slate-400">{ar ? 'مفيش إجازات مسجلة' : 'No leave recorded'}</div>}
            </div>
          </DialogBox>
        </div>
      )}

      {permUser && (
        <div className="fixed inset-0 bg-slate-900/50 z-50 flex items-center justify-center p-4">
          <DialogBox onClose={() => setPermUser(null)} labelledBy="emp-dlg-3" className="bg-white rounded-3xl w-full max-w-lg p-6 shadow-2xl max-h-[85vh] overflow-y-auto">
            <div className="flex justify-between items-center mb-1">
              <h3 id="emp-dlg-3" className="font-bold flex items-center gap-2">
                <KeyRound className="w-4 h-4 text-teal-700" />
                {t('customPermissions')} — {pick(permUser.full_name_en, permUser.full_name_ar)}
              </h3>
              <button type="button" aria-label={ar ? 'إغلاق' : 'Close'} onClick={() => setPermUser(null)}><X className="w-5 h-5" /></button>
            </div>
            <p className="text-[11px] text-slate-500 mb-3">{t('permHint')}</p>
            <div className="font-bold text-xs text-slate-500 uppercase mt-2">{t('capabilitiesSection')}</div>
            <div className="divide-y divide-slate-100">
              {CAP_KEYS.map((k) => permRow(k, t(`cap_${k}`)))}
            </div>
            <div className="font-bold text-xs text-slate-500 uppercase mt-4">{t('pagesSection')}</div>
            <div className="divide-y divide-slate-100">
              {PAGE_KEYS.map((k) => permRow(`page:${k}`, t(`nav_${k}`)))}
            </div>
            <div className="flex justify-end gap-2 pt-4">
              <button type="button" onClick={() => setPermUser(null)} className="px-4 py-2 max-lg:min-h-[44px] rounded-xl border border-slate-200 text-xs font-bold">
                {ar ? 'إلغاء' : 'Cancel'}
              </button>
              <button type="button" onClick={savePerms} className="px-5 py-2 max-lg:min-h-[44px] rounded-xl bg-teal-700 text-white text-xs font-bold">
                {ar ? 'حفظ' : 'Save'}
              </button>
            </div>
          </DialogBox>
        </div>
      )}

      {modalOpen && (
        <div className="fixed inset-0 bg-slate-900/50 z-50 flex items-center justify-center p-4">
          <DialogBox onClose={() => setModalOpen(false)} labelledBy="emp-dlg-4" className="bg-white rounded-3xl w-full max-w-lg p-6 shadow-2xl">
            <div className="flex justify-between items-center mb-4">
              <h3 id="emp-dlg-4" className="font-bold">{ar ? 'إضافة موظف' : 'Add Employee'}</h3>
              <button type="button" aria-label={ar ? 'إغلاق' : 'Close'} onClick={() => setModalOpen(false)}><X className="w-5 h-5" /></button>
            </div>
            <form onSubmit={handleCreate} className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-sm">
              <input maxLength={60} required aria-label={ar ? 'اسم المستخدم' : 'Username'} placeholder={ar ? 'اسم المستخدم *' : 'Username *'} value={form.username} onChange={(e) => setForm({ ...form, username: e.target.value })} dir="ltr" className="max-lg:min-h-[44px] px-3 py-2 rounded-xl border border-slate-200" />
              <input required type="password" aria-label={ar ? 'كلمة المرور' : 'Password'} placeholder={ar ? 'كلمة المرور *' : 'Password *'} value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} dir="ltr" className="max-lg:min-h-[44px] px-3 py-2 rounded-xl border border-slate-200" />
              <input maxLength={120} required aria-label={ar ? 'الاسم بالكامل (EN)' : 'Full Name (EN)'} placeholder={ar ? 'الاسم بالكامل (EN) *' : 'Full Name (EN) *'} value={form.full_name_en} onChange={(e) => setForm({ ...form, full_name_en: e.target.value })} className="max-lg:min-h-[44px] px-3 py-2 rounded-xl border border-slate-200" />
              <input maxLength={120} required aria-label={ar ? 'الاسم بالكامل (عربي)' : 'Full Name (AR)'} placeholder={ar ? 'الاسم بالكامل (عربي) *' : 'Full Name (AR) *'} value={form.full_name_ar} onChange={(e) => setForm({ ...form, full_name_ar: e.target.value })} className="max-lg:min-h-[44px] px-3 py-2 rounded-xl border border-slate-200" />
              <div className="col-span-2">
                <select value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value })} aria-label={ar ? 'الدور' : 'Role'} className="w-full px-3 py-2 max-lg:min-h-[44px] rounded-xl border border-slate-200 bg-white">
                  {(isOwner ? ROLE_ORDER : ROLE_ORDER.filter((r) => r !== 'admin')).map((r) => <option key={r} value={r}>{t(`role_${r}`)}</option>)}
                </select>
                <p className="text-[11px] text-slate-500 mt-1">{ar ? ROLE_HINT[form.role].ar : ROLE_HINT[form.role].en}</p>
              </div>
              <select value={form.branch_id} onChange={(e) => setForm({ ...form, branch_id: Number(e.target.value) })} aria-label={ar ? 'الفرع' : 'Branch'} className="px-3 py-2 max-lg:min-h-[44px] rounded-xl border border-slate-200 bg-white">
                {branches.map((b) => <option key={b.id} value={b.id}>{pick(b.name_en, b.name_ar)}</option>)}
              </select>
              {isOwner ? (
                <input max={100000000} inputMode="decimal" type="text" aria-label={ar ? 'المرتب الشهري (ج.م)' : 'Monthly Salary (EGP)'} placeholder={ar ? 'المرتب الشهري (ج.م)': 'Monthly Salary (EGP)'} value={form.salary} onChange={(e) => setForm({ ...form, salary: e.target.value })} dir="ltr" className="max-lg:min-h-[44px] px-3 py-2 rounded-xl border border-slate-200" />
              ) : (
                <p className="text-[11px] text-slate-500 px-1 py-2">{ar ? 'المرتب بيحدده المالك بعد إنشاء الحساب.' : 'The owner sets the salary after the account is created.'}</p>
              )}
              <input maxLength={40} inputMode="tel" aria-label={ar ? 'التليفون' : 'Phone'} placeholder={ar ? 'التليفون' : 'Phone'} value={form.phone} onChange={(e) => setForm({ ...form, phone: digitsToAscii(e.target.value) })} dir="ltr" className="max-lg:min-h-[44px] px-3 py-2 rounded-xl border border-slate-200" />
              <input maxLength={120} aria-label={ar ? 'مواعيد الشفت' : 'Shift Schedule'} placeholder={ar ? 'مواعيد الشفت' : 'Shift Schedule'} value={form.shift_schedule} onChange={(e) => setForm({ ...form, shift_schedule: e.target.value })} className="max-lg:min-h-[44px] px-3 py-2 rounded-xl border border-slate-200" />
              <select value={form.weekly_off} onChange={(e) => setForm({ ...form, weekly_off: e.target.value })} title={ar ? 'الإجازة الأسبوعية' : 'Weekly day off'} className="max-lg:min-h-[44px] px-3 py-2 rounded-xl border border-slate-200 bg-white">
                {WEEK_DAYS.map((d) => <option key={d.en} value={d.en}>{ar ? `الإجازة: ${d.ar}` : `Day off: ${d.en}`}</option>)}
              </select>
              <div className="col-span-2 flex justify-end gap-2 pt-2">
                <button type="button" onClick={() => setModalOpen(false)} className="px-4 py-2 max-lg:min-h-[44px] rounded-xl border border-slate-200 text-xs font-bold">{ar ? 'إلغاء' : 'Cancel'}</button>
                <button type="submit" className="px-5 py-2 max-lg:min-h-[44px] rounded-xl bg-teal-700 text-white text-xs font-bold">{ar ? 'إنشاء الحساب' : 'Create Account'}</button>
              </div>
            </form>
          </DialogBox>
        </div>
      )}
    </div>
  );
};

