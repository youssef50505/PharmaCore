import { na } from '@/shared/i18n/na';
import React, { useEffect, useState } from 'react';
import { Search, Plus, Award, Shield, Calendar, History, Upload, X, MapPin, Trash2, Pencil } from 'lucide-react';
import { apiRequest } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { customerRecordName } from '@/shared/lib/customerName';
import { formatDate, formatNum } from '@/shared/i18n/i18n';
import { AR_INVOICES, arCountPhrase } from '@/shared/i18n/arabicCount';
import { unitQty } from '@/shared/i18n/units';
import { useSubmitGuard } from '@/shared/hooks/useSubmitGuard';
import { useAbortSignal } from '@/shared/hooks/useAbortSignal';
import { CustomerAccountModal } from '@/modules/customers/components/CustomerAccountModal';
import { PoliciesModal } from '@/modules/customers/components/PoliciesModal';
import { MergeCustomerModal } from '@/modules/customers/components/MergeCustomerModal';
import { RefillRadarPanel } from '@/modules/customers/components/RefillRadarPanel';
import { digitsToAscii } from '@/shared/lib/countInput';
import { ContactsImportDialog } from '@/shared/ui/ContactsImportDialog';
import { canImportContacts } from '@/shared/lib/contactsImport';
import { hasAnyRole, isOwnerRole } from '@/shared/lib/roles';
import { DateField } from '@/shared/ui/DateField';

// The list answers "Restricted (Pharmacist/Admin)" in place of clinical data for roles that may not read it,
// and older records still carry the "N/A" the form used to write for an empty field. Neither belongs on an
// Arabic card: the first is an English API sentinel, the second reads as a value when there is none.
const RESTRICTED_CLINICAL = 'Restricted (Pharmacist/Admin)';
const isEmptyValue = (value?: string | null) => !value || !value.trim() || value.trim() === 'N/A';

const PAGE_SIZE = 100;  // the API's default page, asked for explicitly so paging can continue past it

export const CustomersPage: React.FC = () => {
  const { user, lang, pick, money, notify } = useApp();
  const [policyCust, setPolicyCust] = useState<any>(null);
  const [mergeCust, setMergeCust] = useState<any>(null);
  const [accountCust, setAccountCust] = useState<any>(null);
  const [customers, setCustomers] = useState<any[]>([]);
  const [loading, setLoading] = useState(true);
  // The list comes a page at a time: a pharmacy passes 100 customers in its first months, and the
  // endpoint answers at most 100 rows when no limit is asked for, so a single request silently hid
  // everyone past the first hundred.
  const [hasMore, setHasMore] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [search, setSearch] = useState('');
  const [modalOpen, setModalOpen] = useState(false);
  const [importOpen, setImportOpen] = useState(false);
  const [historyCust, setHistoryCust] = useState<any>(null);
  // The customer card had no way to correct a person: a wrong digit in a phone number stayed wrong, and the
  // only path was to add a second customer, which split the debt and the history between two cards.
  const [editCust, setEditCust] = useState<any>(null);
  const [editForm, setEditForm] = useState({ name: '', phone: '', address: '' });
  const [editShared, setEditShared] = useState<string | null>(null);
  const [purchases, setPurchases] = useState<any[]>([]);
  const [historyFailed, setHistoryFailed] = useState(false);
  // A number already on file is a warning, not a wall: one family often gives the pharmacy a single line, so the
  // pharmacist sees who has it and chooses between opening that customer and adding a second one on the number.
  const [sharedPhone, setSharedPhone] = useState<string | null>(null);
  const guard = useSubmitGuard();
  const nextSignal = useAbortSignal();
  const nextHistorySignal = useAbortSignal();
  const [form, setForm] = useState({
    name_en: '',
    phone: '',
    email: '',
    address: '',
    allergies: '',
    chronic_conditions: '',
    notes: '',
    next_refill_date: '',
  });

  const load = async (append = false) => {
    const signal = nextSignal();
    if (append) setLoadingMore(true);
    else setLoading(true);
    const params = new URLSearchParams({ limit: String(PAGE_SIZE), offset: String(append ? customers.length : 0) });
    if (search.trim()) params.set('search', search.trim());
    try {
      const data = await apiRequest<any[]>(`/api/customers?${params.toString()}`, { signal });
      if (signal.aborted) return;
      setCustomers((prev) => (append ? [...prev, ...data] : data));
      setHasMore(data.length === PAGE_SIZE);
    } catch (err: any) {
      if (err?.name === 'AbortError' || signal.aborted) return;
      notify(err.message, 'error');
    } finally {
      if (!signal.aborted) {
        setLoading(false);
        setLoadingMore(false);
      }
    }
  };

  useEffect(() => {
    load();
  }, [search]);

  const submitCustomer = (allowSharedPhone: boolean) =>
    guard(async () => {
      try {
        await apiRequest('/api/customers', {
          method: 'POST',
          // an empty box is an empty field, not the literal "N/A" that used to land in the record
          body: JSON.stringify({ ...form, allow_shared_phone: allowSharedPhone, email: form.email.trim(), allergies: form.allergies.trim(), chronic_conditions: form.chronic_conditions.trim(), notes: form.notes.trim(), next_refill_date: form.next_refill_date || null }),
        });
        notify(pick('Customer added', 'تم إضافة العميل'));
        setModalOpen(false);
        setSharedPhone(null);
        setForm({ name_en: '', phone: '', email: '', address: '', allergies: '', chronic_conditions: '', notes: '', next_refill_date: '' });
        load();
      } catch (err: any) {
        if (err?.code === 'customer_phone_shared') {
          setSharedPhone(err.message);
          return;
        }
        notify(err.message, 'error');
      }
    });

  const handleSave = (e: React.FormEvent) => {
    e.preventDefault();
    setSharedPhone(null);
    return submitCustomer(false);
  };

  const clinicalValue = (value?: string | null) => {
    if (value === RESTRICTED_CLINICAL) return pick(RESTRICTED_CLINICAL, 'محجوبة (صيدلي/مالك)');
    if (isEmptyValue(value)) return pick('None recorded', 'لا يوجد');
    return value as string;
  };

  const methodLabel = (m: string) => ({ cash: pick('Cash', 'كاش'), card: pick('Card', 'كارت'), instapay: pick('InstaPay', 'إنستا باي'), wallet: pick('Wallet', 'محفظة') } as Record<string, string>)[m] || m;

  // A duplicate card (the same person added twice) has to be clearable, or their debt and history stay
  // split for good. A card holding an invoice, a payment or an insurance policy is never deleted - the
  // server sets it inactive instead, and answers which of the two happened.
  const deleteCustomer = (c: any) => {
    const who = customerRecordName(c, lang);
    const ok = window.confirm(pick(
      `Remove ${who}? A card with no invoices, payments or insurance is deleted. A card that has any of them is set inactive instead, and its invoices stay.`,
      `إزالة ${who}؟ الكارت اللي مفيهوش فواتير ولا دفعات ولا تأمين بيتمسح. الكارت اللي عليه أي حاجة من دول بيتوقف بدل ما يتمسح، وفواتيره بتفضل زي ما هي.`));
    if (!ok) return;
    return guard(async () => {
      try {
        const res: any = await apiRequest(`/api/customers/${c.id}`, { method: 'DELETE' });
        if (res?.status === 'inactive') {
          notify(pick(
            `${who} has invoices or payments on file, so the card was set inactive instead of deleted. The invoices are still there.`,
            `${who} عليه فواتير أو دفعات مسجلة، فالكارت اتعمله إيقاف بدل ما يتمسح. الفواتير زي ما هي.`));
        } else {
          notify(pick('Customer deleted', 'اتمسح العميل'));
        }
        load();
      } catch (err: any) {
        notify(err.message, 'error');
      }
    });
  };

  const openEdit = (c: any) => {
    setEditCust(c);
    // the name this screen shows is the name being edited: the Arabic one in an Arabic screen, the other otherwise
    setEditForm({ name: customerRecordName(c, lang) || '', phone: c.phone || '', address: c.address || '' });
    setEditShared(null);
  };

  const saveEdit = (e: React.FormEvent, allowShared = false) => {
    e.preventDefault();
    if (!editCust) return;
    return guard(async () => {
      const name = editForm.name.trim();
      const phone = editForm.phone.trim();
      const address = editForm.address.trim();
      if (!name || !phone || !address) {
        notify(pick('Name, phone and address cannot be empty.', 'الاسم والتليفون والعنوان مينفعش يفضلوا فاضيين.'), 'error');
        return;
      }
      // written back to the field the card read it from, so a name edited in Arabic stays the Arabic name
      const nameField = lang === 'ar' && editCust.name_ar ? 'name_ar' : 'name_en';
      try {
        await apiRequest(`/api/customers/${editCust.id}`, {
          method: 'PUT',
          body: JSON.stringify({ [nameField]: name, phone, address, ...(allowShared ? { allow_shared_phone: true } : {}) }),
        });
        notify(pick('Customer details saved', 'اتحفظت بيانات العميل'));
        setEditCust(null);
        setEditShared(null);
        load();
      } catch (err: any) {
        // A number another customer has is the pharmacist's decision, not a dead end: the same panel the add
        // form shows, with the number still in the field so it can be corrected or kept.
        if (err?.code === 'customer_phone_shared') {
          setEditShared(err.message);
          return;
        }
        notify(err.message, 'error');
      }
    });
  };

  const openHistory = async (c: any) => {
    // A slow answer for the customer opened first must not land in the list of the customer opened next:
    // the header would name one customer over another customer's invoices. Each open drops the last request.
    const signal = nextHistorySignal();
    setHistoryCust(c);
    setPurchases([]);
    setHistoryFailed(false);
    try {
      const rows = await apiRequest<any[]>(`/api/customers/${c.id}/purchases`, { signal });
      if (signal.aborted) return;
      setPurchases(rows);
    } catch (err: any) {
      if (err?.name === 'AbortError' || signal.aborted) return;
      // an empty list here is not "this customer never bought anything": say the list could not be read
      setHistoryFailed(true);
      notify(err.message, 'error');
    }
  };

  const closeHistory = () => {
    nextHistorySignal();
    setHistoryCust(null);
  };

  return (
    <div className="space-y-5">
      <div className="bg-white rounded-2xl border border-slate-200 p-4 flex flex-wrap items-center justify-between gap-3">
        <div className="relative flex-1 min-w-[240px]">
          <Search className="w-4 h-4 text-slate-400 absolute start-3.5 top-1/2 -translate-y-1/2" />
          <input aria-label={lang === 'ar' ? 'بحث بكود العميل أو الاسم أو التليفون أو العنوان...' : 'Search by code, name, phone or address...'}
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder={lang === 'ar' ? 'بحث بكود العميل أو الاسم أو التليفون أو العنوان...' : 'Search by code, name, phone or address...'}
            className="w-full ps-10 pe-4 py-2 rounded-xl border border-slate-200 text-sm outline-none focus:border-teal-600"
          />
        </div>
        {canImportContacts(user?.role) && (
          <button
            onClick={() => setImportOpen(true)}
            className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl border border-slate-200 bg-white hover:bg-slate-50 text-xs font-bold cursor-pointer"
            data-testid="customers-import-open"
          >
            <Upload className="w-4 h-4" />
            {lang === 'ar' ? 'استيراد' : 'Import'}
          </button>
        )}
        <button
          onClick={() => setModalOpen(true)}
          className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-teal-700 hover:bg-teal-800 text-white text-xs font-bold cursor-pointer"
        >
          <Plus className="w-4 h-4" />
          {lang === 'ar' ? 'عميل جديد' : 'Add Customer'}
        </button>
      </div>

      {!loading && customers.length === 0 && (
        <div className="bg-white rounded-2xl border border-slate-200 p-10 text-center">
          <p className="text-sm font-medium text-slate-600">
            {search.trim()
              ? lang === 'ar'
                ? 'لا يوجد عملاء مطابقون للبحث'
                : 'No customers match your search.'
              : lang === 'ar'
              ? 'لا يوجد عملاء مسجلون بعد. ضيف أول عميل من زرار «عميل جديد».'
              : 'No customers yet. Add your first customer using «New Customer».'}
          </p>
        </div>
      )}

      <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
        {customers.map((c) => (
          <div key={c.id} className="bg-white rounded-2xl border border-slate-200 p-5 flex flex-col justify-between gap-3">
            <div>
              <div className="flex items-start justify-between gap-2">
                <div>
                  <h3 className="font-bold text-slate-900">{customerRecordName(c, lang)}</h3>
                  <div className="text-xs font-mono text-slate-500 mt-0.5"><span className="inline-block px-1.5 py-0.5 rounded bg-teal-50 text-teal-700 font-bold me-1.5">{c.code}</span>{c.phone}</div>
                </div>
                <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-amber-50 border border-amber-200 text-amber-800 text-xs font-bold whitespace-nowrap shrink-0">
                  <Award className="w-3.5 h-3.5" />
                  {formatNum(c.loyalty_points, lang)} {lang === 'ar' ? 'نقطة' : 'pts'}
                </span>
              </div>
              <div className="mt-2 flex items-start gap-1.5 text-xs font-semibold text-slate-700" dir="auto">
                <MapPin className="w-3.5 h-3.5 mt-0.5 shrink-0 text-teal-700" />
                {c.address ? c.address : <span className="text-rose-600">{lang === 'ar' ? 'لا يوجد عنوان، من فضلك أضفه' : 'No address on file'}</span>}
              </div>

              <div className="mt-3 p-3 rounded-xl bg-slate-50 border border-slate-100 space-y-1.5 text-xs">
                <div className="flex items-center gap-1.5 text-slate-500 font-semibold">
                  <Shield className="w-3.5 h-3.5 text-teal-600" />
                  {lang === 'ar' ? 'البيانات الصحية (محمية بالصلاحيات)' : 'Clinical Profile (Role-Protected)'}
                </div>
                <div className="flex flex-wrap items-baseline gap-1"><span className="text-slate-400 shrink-0">{pick('Allergies:', 'الحساسية:')}</span> <span className="font-medium text-rose-700 break-words" dir="auto">{clinicalValue(c.allergies)}</span></div>
                <div className="flex flex-wrap items-baseline gap-1"><span className="text-slate-400 shrink-0">{pick('Chronic:', 'الأمراض المزمنة:')}</span> <span className="font-medium text-slate-700 break-words" dir="auto">{clinicalValue(c.chronic_conditions)}</span></div>
              </div>

              <div className="mt-2 text-xs text-slate-600 space-y-0.5">
                <div><span className="text-slate-400">{lang === 'ar' ? 'الإيميل' : 'Email'}:</span> <span className="font-medium" dir="ltr">{isEmptyValue(c.email) ? na(null) : c.email}</span></div>
                <div><span className="text-slate-400">{lang === 'ar' ? 'ملاحظات' : 'Notes'}:</span> <span className="font-medium">{isEmptyValue(c.notes) ? na(null) : c.notes}</span></div>
              </div>
              <div className="mt-2.5 inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-sky-50 text-sky-700 text-xs font-semibold">
                <Calendar className="w-3.5 h-3.5" />
                {lang === 'ar' ? `موعد إعادة الصرف: ${na(c.next_refill_date && formatDate(c.next_refill_date, lang))}` : `Next Refill: ${na(c.next_refill_date && formatDate(c.next_refill_date, lang))}`}
              </div>
            </div>

            <div className="pt-3 border-t border-slate-100 space-y-2 text-xs">
              <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-0.5">
                <div className="text-slate-400 whitespace-nowrap">
                  {lang === 'ar'
                    ? arCountPhrase(c.total_orders, AR_INVOICES, (n) => formatNum(n, lang))
                    : `${formatNum(c.total_orders, lang)} ${c.total_orders === 1 ? 'order' : 'orders'}`} • <bdi dir="ltr">{money(c.total_spent)}</bdi>
                </div>
                {c.debt_balance > 0 && (
                  <div className="text-rose-600 font-bold whitespace-nowrap">
                    {lang === 'ar' ? 'مديونية:' : 'Debt:'} <bdi dir="ltr">{money(c.debt_balance)}</bdi>
                  </div>
                )}
                {c.credit_limit != null && (
                  <div className="text-slate-500 whitespace-nowrap">
                    {lang === 'ar' ? 'حد الائتمان:' : 'Limit:'} <bdi dir="ltr">{money(c.credit_limit)}</bdi>
                  </div>
                )}
              </div>
              <div className="flex flex-wrap items-center gap-2">
              {/* Joining two cards of the same person moves money and history: owner/admin only, and it
                  opens on a preview rather than doing anything from the list. */}
              {isOwnerRole(user?.role) && (
                <button
                  onClick={() => setMergeCust(c)}
                  className="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl bg-indigo-50 hover:bg-indigo-100 text-indigo-700 font-semibold cursor-pointer"
                >
                  {lang === 'ar' ? 'دمج' : 'Merge'}
                </button>
              )}
              {hasAnyRole(user?.role, ['admin', 'pharmacist']) && (
                <button
                  onClick={() => deleteCustomer(c)}
                  className="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl bg-rose-50 hover:bg-rose-100 text-rose-700 font-semibold cursor-pointer"
                >
                  <Trash2 className="w-3.5 h-3.5" />
                  {lang === 'ar' ? 'حذف' : 'Delete'}
                </button>
              )}
              {hasAnyRole(user?.role, ['admin', 'pharmacist', 'cashier']) && (
                <button
                  onClick={() => openEdit(c)}
                  className="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl bg-slate-100 hover:bg-slate-200 text-slate-700 font-semibold cursor-pointer"
                >
                  <Pencil className="w-3.5 h-3.5" />
                  {lang === 'ar' ? 'تعديل' : 'Edit'}
                </button>
              )}
              <button
                onClick={() => openHistory(c)}
                className="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl bg-slate-100 hover:bg-slate-200 text-slate-700 font-semibold cursor-pointer"
              >
                <History className="w-3.5 h-3.5" />
                {lang === 'ar' ? 'المشتريات' : 'History'}
              </button>
              <button
                onClick={() => setAccountCust(c)}
                className="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl bg-slate-100 hover:bg-slate-200 text-slate-700 font-semibold cursor-pointer"
              >
                <Calendar className="w-3.5 h-3.5" />
                {lang === 'ar' ? 'الحساب' : 'Account'}
              </button>
              {isOwnerRole(user?.role) && (
                <button
                  onClick={() => setPolicyCust(c)}
                  className="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl bg-slate-100 hover:bg-slate-200 text-slate-700 font-semibold cursor-pointer"
                >
                  <Shield className="w-3.5 h-3.5" />
                  {lang === 'ar' ? 'التأمين' : 'Insurance'}
                </button>
              )}
              </div>
            </div>
          </div>
        ))}
      </div>

      {hasMore && (
        <div className="text-center">
          <button
            onClick={() => load(true)}
            disabled={loadingMore}
            className="inline-flex items-center gap-1.5 px-5 py-2.5 rounded-xl border border-slate-200 bg-white hover:bg-slate-50 text-xs font-bold cursor-pointer disabled:opacity-60"
          >
            {loadingMore ? (lang === 'ar' ? 'بيتحمّل...' : 'Loading...') : (lang === 'ar' ? 'عرض المزيد' : 'Show more')}
          </button>
        </div>
      )}

      <RefillRadarPanel />

      {/* Add Customer Modal */}
      {modalOpen && (
        <div className="fixed inset-0 bg-slate-900/50 z-50 flex items-center justify-center p-4">
          <div className="bg-white rounded-3xl w-full max-w-lg p-6 shadow-2xl">
            <div className="flex justify-between items-center mb-4">
              <h3 className="font-bold">{pick('Add Customer / Patient', 'إضافة عميل / مريض')}</h3>
              <button onClick={() => setModalOpen(false)}><X className="w-5 h-5" /></button>
            </div>
            <form onSubmit={handleSave} className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-sm">
              <input aria-label={pick('Customer name (Arabic or English) *', 'اسم العميل (بالعربي) *')} required dir="auto" placeholder={pick('Customer name (Arabic or English) *', 'اسم العميل (بالعربي) *')} value={form.name_en} onChange={(e) => setForm({ ...form, name_en: e.target.value })} className="px-3 py-2 rounded-xl border border-slate-200" />
              <input aria-label={pick('Phone Number *', 'رقم الموبايل *')} required inputMode="tel" dir="ltr" placeholder={pick('Phone Number *', 'رقم الموبايل *')} value={form.phone} onChange={(e) => setForm({ ...form, phone: digitsToAscii(e.target.value) })} className="px-3 py-2 rounded-xl border border-slate-200" />
              <input aria-label={pick('Full address (street, area, city) *', 'العنوان بالتفصيل (الشارع، المنطقة، المدينة) *')} required dir="auto" placeholder={pick('Full address (street, area, city) *', 'العنوان بالتفصيل (الشارع، المنطقة، المدينة) *')} value={form.address} onChange={(e) => setForm({ ...form, address: e.target.value })} className="sm:col-span-2 px-3 py-2.5 rounded-xl border-2 border-teal-300 bg-teal-50/40 font-semibold" />
              <input aria-label={pick('Email', 'البريد الإلكتروني')} placeholder={pick('Email', 'البريد الإلكتروني')} value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} className="px-3 py-2 rounded-xl border border-slate-200" />
              <input aria-label={pick('Allergies (e.g. Penicillin)', 'الحساسية (مثال: بنسلين)')} placeholder={pick('Allergies (e.g. Penicillin)', 'الحساسية (مثال: بنسلين)')} value={form.allergies} onChange={(e) => setForm({ ...form, allergies: e.target.value })} className="px-3 py-2 rounded-xl border border-slate-200" />
              <input aria-label={pick('Chronic Conditions', 'الأمراض المزمنة')} placeholder={pick('Chronic Conditions', 'الأمراض المزمنة')} value={form.chronic_conditions} onChange={(e) => setForm({ ...form, chronic_conditions: e.target.value })} className="px-3 py-2 rounded-xl border border-slate-200" />
              <DateField value={form.next_refill_date} onChange={(v) => setForm({ ...form, next_refill_date: v })} className="px-3 py-2 rounded-xl border border-slate-200" />
              {sharedPhone && (
                <div data-testid="shared-phone-warning" className="sm:col-span-2 rounded-xl border border-amber-300 bg-amber-50 p-3 text-xs text-amber-900 space-y-2">
                  <div>{sharedPhone}</div>
                  <div className="flex flex-wrap gap-2">
                    <button type="button" data-testid="shared-phone-add" onClick={() => submitCustomer(true)} className="px-3 py-1.5 rounded-lg bg-amber-700 text-white text-xs font-bold cursor-pointer">
                      {pick('Add on this number', 'أضف بالرقم ده')}
                    </button>
                    <button type="button" onClick={() => { setModalOpen(false); setSharedPhone(null); setSearch(form.phone.trim()); }} className="px-3 py-1.5 rounded-lg border border-amber-300 bg-white text-xs font-bold cursor-pointer">
                      {pick('Open the customer', 'افتح العميل')}
                    </button>
                  </div>
                </div>
              )}
              <div className="sm:col-span-2 flex justify-end gap-2 pt-2">
                <button type="button" onClick={() => setModalOpen(false)} className="px-4 py-2 rounded-xl border border-slate-200 text-xs font-bold">{pick('Cancel', 'إلغاء')}</button>
                <button type="submit" className="px-5 py-2 rounded-xl bg-teal-700 text-white text-xs font-bold">{pick('Save Customer', 'حفظ العميل')}</button>
              </div>
            </form>
          </div>
        </div>
      )}

      {importOpen && (
        <ContactsImportDialog kind="customers" onClose={() => setImportOpen(false)} onApplied={() => { setImportOpen(false); load(); }} />
      )}
      {editCust && (
        <div className="fixed inset-0 bg-slate-900/50 z-50 flex items-center justify-center p-4">
          <div data-testid="customer-edit" className="bg-white rounded-3xl w-full max-w-lg p-6 shadow-2xl">
            <div className="flex justify-between items-center mb-4">
              <h3 className="font-bold">{pick('Edit customer', 'تعديل بيانات العميل')}</h3>
              <button onClick={() => setEditCust(null)} aria-label={pick('Close', 'إغلاق')}><X className="w-5 h-5" /></button>
            </div>
            <form onSubmit={saveEdit} className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-sm">
              <input aria-label={pick('Customer name *', 'اسم العميل *')} required dir="auto" data-testid="edit-name" value={editForm.name} onChange={(e) => setEditForm({ ...editForm, name: e.target.value })} placeholder={pick('Customer name *', 'اسم العميل *')} className="px-3 py-2 rounded-xl border border-slate-200" />
              <input aria-label={pick('Phone Number *', 'رقم الموبايل *')} required inputMode="tel" dir="ltr" data-testid="edit-phone" value={editForm.phone} onChange={(e) => setEditForm({ ...editForm, phone: digitsToAscii(e.target.value) })} placeholder={pick('Phone Number *', 'رقم الموبايل *')} className="px-3 py-2 rounded-xl border border-slate-200" />
              <input aria-label={pick('Full address (street, area, city) *', 'العنوان بالتفصيل (الشارع، المنطقة، المدينة) *')} required dir="auto" data-testid="edit-address" value={editForm.address} onChange={(e) => setEditForm({ ...editForm, address: e.target.value })} placeholder={pick('Full address (street, area, city) *', 'العنوان بالتفصيل (الشارع، المنطقة، المدينة) *')} className="sm:col-span-2 px-3 py-2.5 rounded-xl border-2 border-teal-300 bg-teal-50/40 font-semibold" />
              {editShared && (
                <div data-testid="edit-shared-phone" className="sm:col-span-2 rounded-xl border border-amber-300 bg-amber-50 p-3 text-xs text-amber-900 space-y-2">
                  <div>{editShared}</div>
                  <div className="flex flex-wrap gap-2">
                    <button type="button" data-testid="edit-shared-add" onClick={(e) => saveEdit(e, true)} className="px-3 py-1.5 rounded-lg bg-amber-700 text-white text-xs font-bold cursor-pointer">
                      {pick('Add on this number', 'أضف بالرقم ده')}
                    </button>
                    <button type="button" data-testid="edit-shared-open" onClick={() => { setEditCust(null); setEditShared(null); setSearch(editForm.phone.trim()); }} className="px-3 py-1.5 rounded-lg border border-amber-300 bg-white text-xs font-bold cursor-pointer">
                      {pick('Open the customer', 'افتح العميل')}
                    </button>
                  </div>
                </div>
              )}
              <div className="sm:col-span-2 flex justify-end gap-2 pt-2">
                <button type="button" onClick={() => setEditCust(null)} className="px-4 py-2 rounded-xl border border-slate-200 text-xs font-bold">{pick('Cancel', 'إلغاء')}</button>
                <button type="submit" data-testid="edit-save" className="px-5 py-2 rounded-xl bg-teal-700 text-white text-xs font-bold">{pick('Save', 'حفظ')}</button>
              </div>
            </form>
          </div>
        </div>
      )}
      {accountCust && <CustomerAccountModal customer={accountCust} onClose={() => setAccountCust(null)} onChanged={load} />}
      {policyCust && <PoliciesModal customer={policyCust} onClose={() => setPolicyCust(null)} />}
      {mergeCust && <MergeCustomerModal customer={mergeCust} onClose={() => setMergeCust(null)} onMerged={() => { setMergeCust(null); load(); }} />}

      {/* Purchase History Modal */}
      {historyCust && (
        <div className="fixed inset-0 bg-slate-900/50 z-50 flex items-center justify-center p-4">
          <div className="bg-white rounded-3xl w-full max-w-xl max-h-[80vh] overflow-y-auto p-6 shadow-2xl">
            <div className="flex justify-between items-center mb-4">
              <h3 className="font-bold">
                {customerRecordName(historyCust, lang)} — {lang === 'ar' ? 'سجل المشتريات' : 'Purchases'}
              </h3>
              <button onClick={closeHistory} aria-label={lang === 'ar' ? 'إغلاق' : 'Close'}><X className="w-5 h-5" /></button>
            </div>
            <div className="space-y-3">
              {purchases.map((p) => (
                <div key={p.id} className="p-3.5 rounded-2xl border border-slate-200 text-xs">
                  <div className="flex justify-between font-bold">
                    <span className="font-mono text-teal-700">{p.invoice_number}</span>
                    <span>{money(p.total_amount)}</span>
                  </div>
                  <div className="text-slate-400 mt-0.5">{formatDate(p.created_at, lang, true)} • {methodLabel(p.payment_method)}</div>
                  <div className="mt-2 space-y-1">
                    {p.items.map((it: any, i: number) => (
                      <div key={i} className="flex justify-between text-slate-600">
                        <span>{pick(it.name_en, it.name_ar)} · {unitQty(it.quantity, it.unit, lang, (n) => formatNum(n, lang))}</span>
                        <span>{money(it.line_total)}</span>
                      </div>
                    ))}
                  </div>
                </div>
              ))}
              {historyFailed && (
                <div data-testid="history-failed" className="rounded-xl border border-rose-200 bg-rose-50 p-3 text-xs text-rose-800 space-y-2">
                  <div>{pick('Could not read this customer\'s purchase history.', 'مش قادرين نقرا سجل مشتريات العميل.')}</div>
                  <button type="button" onClick={() => openHistory(historyCust)} className="px-3 py-1.5 rounded-lg border border-rose-300 bg-white text-xs font-bold cursor-pointer">
                    {pick('Try again', 'جرّب تاني')}
                  </button>
                </div>
              )}
              {!historyFailed && purchases.length === 0 && <div className="text-center text-slate-400 text-xs py-6">{pick('No purchase invoices yet.', 'لا توجد فواتير شراء بعد.')}</div>}
            </div>
          </div>
        </div>
      )}
    </div>
  );
};

