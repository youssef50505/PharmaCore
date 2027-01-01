import { na } from '@/shared/i18n/na';
import React, { useEffect, useRef, useState } from 'react';
import {
  Search,
  Plus,
  Download,
  Upload,
  Edit3,
  History,
  PackagePlus,
  ShieldAlert,
  X,
  Trash2,
  FileSpreadsheet,
  AlertTriangle,
} from 'lucide-react';
import { apiDownload, apiRequest, MEDICINES_PAGE_SIZE } from '@/shared/api/api';
import { useApp } from '@/shared/state/AppContext';
import { formatDate, formatNum, formatPct } from '@/shared/i18n/i18n';
import { AR_DAYS, arCountPhrase } from '@/shared/i18n/arabicCount';
import { availabilityQty, availabilityTone } from '@/shared/lib/availability';
import { MedicineItem } from '@/shared/types';
import { DialogBox } from '@/shared/ui/DialogBox';
import { MedImage, shrinkImage } from '@/shared/ui/MedImage';
import { useSubmitGuard } from '@/shared/hooks/useSubmitGuard';
import { localIsoDate } from '@/shared/i18n/localDate';
import { countErrorText, parseCount, parseMoney } from '@/shared/lib/countInput';
import { CatalogImportPage } from '@/modules/catalog/pages/CatalogImportPage';
import { PriceHistoryList } from '@/modules/catalog/components/PriceHistoryList';
import { ScanBox } from '../components/ScanBox';
import { fillEmpty } from '../lib/scanBox';
import { movementTypeLabel } from '@/modules/inventory/movementTypes';
import { hasAnyRole } from '@/shared/lib/roles';
import { internalEan13 } from '../lib/barcode';
import { DateField } from '@/shared/ui/DateField';

// The category names a pharmacy reads and picks. They are the stored values too (the seed and the 0101 migration
// write Arabic), so the filter sends what the row holds.
const CATEGORIES = ['All', 'مسكنات', 'مضادات حيوية', 'القلب والأوعية', 'السكري', 'الجهاز الهضمي', 'الجهاز التنفسي', 'مضادات التخثر', 'البرد والإنفلونزا', 'فيتامينات ومكملات', 'موضعي', 'الحساسية', 'إسعافات أولية', 'مستحضرات تجميل', 'عام'];
/** An English name left on a row that has not been through the migration yet still reads Arabic on screen. */
const CATEGORY_AR: Record<string, string> = {
  Analgesics: 'مسكنات', Antibiotics: 'مضادات حيوية', Cardiovascular: 'القلب والأوعية', Diabetes: 'السكري',
  Gastrointestinal: 'الجهاز الهضمي', Respiratory: 'الجهاز التنفسي', Anticoagulants: 'مضادات التخثر',
  'Cold & Flu': 'البرد والإنفلونزا', Vitamins: 'فيتامينات ومكملات', Allergy: 'الحساسية', Topical: 'موضعي',
  'First Aid': 'إسعافات أولية', Cosmetics: 'مستحضرات تجميل', General: 'عام',
};
const categoryLabel = (v: string) => CATEGORY_AR[v] ?? v;
const DOSAGE_FORMS = ['Tablet', 'Capsule', 'Syrup', 'Injection', 'Inhaler', 'Gel', 'Cream', 'Drops', 'Solution', 'Suppository'];

// A cleared number field must stay empty so the required check fires; Number('') would snap it to 0.
const num = (e: any): any => (e.target.value === '' ? '' : Number(e.target.value));

export const MedicinesPage: React.FC = () => {
  const { user, lang, t, pick, money, selectedBranchId, branches, notify } = useApp();
  const L = (ar: string, en: string) => (lang === 'ar' ? ar : en);
  const [medicines, setMedicines] = useState<MedicineItem[]>([]);
  const [search, setSearch] = useState('');
  const [category, setCategory] = useState('All');
  const [lowStockOnly, setLowStockOnly] = useState(false);
  const [loading, setLoading] = useState(true);
  const [showImport, setShowImport] = useState(false);
  const guard = useSubmitGuard();

  const [modalOpen, setModalOpen] = useState(false);
  // Barcodes that fail the GS1 check digit (#1737): the old form invented codes shaped like Egyptian GTINs with no
  // check digit, so the owner resolves each one - keep the number, or replace it with a generated in-store code.
  const [reviewOpen, setReviewOpen] = useState(false);
  const [review, setReview] = useState<{ count: number; medicines: any[] } | null>(null);
  const [editing, setEditing] = useState<MedicineItem | null>(null);
  const [batchMed, setBatchMed] = useState<MedicineItem | null>(null);
  const [historyMed, setHistoryMed] = useState<MedicineItem | null>(null);
  const [historyRows, setHistoryRows] = useState<any[]>([]);
  const photoRef = useRef<HTMLInputElement>(null);
  const [photoData, setPhotoData] = useState<string | null>(null); // new photo chosen (data URL)
  // A selling price that moves past the shop's limit comes back as 422 with a code: the owner confirms it here and
  // the same edit is sent again with the approval the server asks for. The limit itself is never copied into the
  // screen: the server owns the number and says it in the refusal.
  const [priceApproval, setPriceApproval] = useState<{ message: string; fields: Record<string, any> } | null>(null);

  const canManage = user && hasAnyRole(user.role, ['admin', 'pharmacist', 'inventory_manager']);
  // The owner is the only role the server lets approve a price past the limit, so the button is the owner's too:
  // a pharmacist pressing it could only collect a 403 (#1969 follow-up).
  const canApprovePriceChange = user?.role === 'admin';

  const [form, setForm] = useState({
    name_en: '',
    name_ar: '',
    brand_name: '',
    active_ingredient: '',
    barcode: '',
    no_barcode_on_pack: false,
    category: 'عام',
    manufacturer: '',
    dosage_form: 'Tablet',
    strength: '',
    package_size: '',
    strips_per_box: '1',
    tablets_per_strip: '1',
    purchase_price: '0',
    selling_price: '0',
    min_stock: '15',
    storage_requirements: 'Room temp (<25°C)',
    requires_prescription: false,
    controlled_class: '',
    initial_quantity: '20',
    batch_number: '',
    expiry_date: localIsoDate(new Date(Date.now() + 365 * 86400000)),
  });

  const [batchForm, setBatchForm] = useState({
    branch_id: selectedBranchId || branches[0]?.id || 1,
    batch_number: '',
    expiry_date: localIsoDate(new Date(Date.now() + 365 * 86400000)),
    quantity: '30',
    purchase_price: '0',
  });

  // Paged list: the first page loads on every filter change, "load more" appends the next one.
  // loadSeq drops answers that belong to an older search (fast typing / filter changes).
  const [total, setTotal] = useState(0);
  const [loadingMore, setLoadingMore] = useState(false);
  const loadSeq = useRef(0);

  const buildQuery = (offset: number) => {
      const qs = new URLSearchParams();
      if (search.trim()) qs.set('search', search.trim());
      if (category !== 'All') qs.set('category', category);
      if (selectedBranchId) qs.set('branch_id', String(selectedBranchId));
      if (lowStockOnly) qs.set('low_stock_only', 'true');
      qs.set('limit', String(MEDICINES_PAGE_SIZE));
      qs.set('offset', String(offset));
      return qs;
  };

  const load = async () => {
    const seq = ++loadSeq.current;
    setLoading(true);
    try {
      const meta: { total?: number } = {};
      const data = await apiRequest<MedicineItem[]>(`/api/medicines?${buildQuery(0).toString()}`, {}, meta);
      if (seq !== loadSeq.current) return;
      setMedicines(data);
      setTotal(meta.total ?? data.length);
    } catch (err: any) {
      if (seq === loadSeq.current) notify(err.message, 'error');
    } finally {
      if (seq === loadSeq.current) setLoading(false);
    }
  };

  const loadMore = async () => {
    const seq = loadSeq.current;
    setLoadingMore(true);
    try {
      const meta: { total?: number } = {};
      const data = await apiRequest<MedicineItem[]>(`/api/medicines?${buildQuery(medicines.length).toString()}`, {}, meta);
      if (seq !== loadSeq.current) return;
      setMedicines((prev) => {
        const seen = new Set(prev.map((m) => m.id));
        return [...prev, ...data.filter((m) => !seen.has(m.id))];
      });
      if (meta.total != null) setTotal(meta.total);
    } catch (err: any) {
      if (seq === loadSeq.current) notify(err.message, 'error');
    } finally {
      setLoadingMore(false);
    }
  };

  useEffect(() => {
    load();
  }, [search, category, lowStockOnly, selectedBranchId]);

  const loadReview = async () => {
    try {
      setReview(await apiRequest<{ count: number; medicines: any[] }>('/api/medicines/barcode-review'));
    } catch (err: any) {
      notify(err.message, 'error');
    }
  };

  const openReview = async () => {
    setReviewOpen(true);
    await loadReview();
  };

  const resolveBarcode = async (id: number, action: 'kept' | 'replaced') => {
    try {
      await apiRequest(`/api/medicines/${id}/barcode-review`, { method: 'POST', body: JSON.stringify({ action }) });
      notify(action === 'kept'
        ? pick('Kept as it is.', 'اتساب زي ما هو.')
        : pick('Replaced with an in-store barcode.', 'اتبدّل بباركود داخلي.'), 'success');
      await loadReview();
      await load();
    } catch (err: any) {
      notify(err.message, 'error');
    }
  };

  const openNew = () => {
    setPhotoData(null);
    setEditing(null);
    setForm({
      name_en: '',
      name_ar: '',
      brand_name: '',
      active_ingredient: '',
      // empty, not invented: the barcode is the number printed on the pack, and a made-up one is a number no
      // scanner at the till and no recall lookup will ever find (#1737)
      barcode: '',
      // ...unless the pack carries none, which the owner says out loud and the server then mints for him (#1737)
      no_barcode_on_pack: false,
      category: 'عام',
      manufacturer: '',
      dosage_form: 'Tablet',
      strength: '',
      package_size: '',
    strips_per_box: '1',
    tablets_per_strip: '1',
      purchase_price: '50',
      selling_price: '70',
      min_stock: '15',
      storage_requirements: 'Room temp (<25°C)',
      requires_prescription: false,
      controlled_class: '',
      initial_quantity: '25',
      // never generated: the lot printed on the pack is what a recall looks up (#1462)
      batch_number: '',
      expiry_date: localIsoDate(new Date(Date.now() + 365 * 86400000)),
    });
    setModalOpen(true);
  };

  const openEdit = (m: MedicineItem) => {
    setPhotoData(null);
    setEditing(m);
    setForm({
      name_en: m.name_en,
      name_ar: m.name_ar,
      brand_name: m.brand_name,
      active_ingredient: m.active_ingredient,
      barcode: m.barcode,
      no_barcode_on_pack: (m as any).barcode_kind === 'in_store',
      category: m.category,
      manufacturer: m.manufacturer,
      dosage_form: m.dosage_form,
      strength: m.strength,
      package_size: m.package_size,
      strips_per_box: String(m.strips_per_box || 1),
      tablets_per_strip: String(m.tablets_per_strip || 1),
      purchase_price: String(m.purchase_price),
      selling_price: String(m.selling_price),
      min_stock: String(m.min_stock),
      storage_requirements: m.storage_requirements,
      requires_prescription: m.requires_prescription,
      controlled_class: m.controlled_class || '',
      initial_quantity: '0',
      batch_number: '',
      expiry_date: '',
    });
    setModalOpen(true);
  };

  const handleSave = (e: React.FormEvent) => {
    e.preventDefault();
    // the fields are plain text so an Arabic keyboard works; parse what was typed here
    const spb = parseCount(form.strips_per_box);
    const tps = parseCount(form.tablets_per_strip);
    const mst = parseCount(form.min_stock);
    const qty0 = parseCount(form.initial_quantity);
    const pp = parseMoney(form.purchase_price);
    const sp = parseMoney(form.selling_price);
    const countBad = [spb, tps, mst, qty0].find((r) => 'error' in r);
    if (countBad && 'error' in countBad) { notify(countErrorText(countBad.error, pick), 'error'); return; }
    if (pp === null || sp === null) { notify(pick('Type the price in digits, like 12.50.', 'اكتب السعر بالأرقام، زي 12.50.'), 'error'); return; }
    const stripsPerBox = (('value' in spb ? spb.value : 0)) || 1;
    const tabletsPerStrip = (('value' in tps ? tps.value : 0)) || 1;
    const minStock = 'value' in mst ? mst.value : 0;
    const initialQty = 'value' in qty0 ? qty0.value : 0;
    // opening stock is stock under a lot: it needs the number printed on the pack (#1462)
    if (!editing && initialQty > 0 && !form.batch_number.trim()) {
      notify(pick('Type the batch number printed on the pack. Opening stock cannot be saved without it.', 'اكتب رقم التشغيلة المطبوع على العبوة. مينفعش نحفظ رصيد افتتاحي من غيره.'), 'error');
      return;
    }
    return guard(async () => {
    try {
      let savedId: number | null = null;
      if (editing) {
        savedId = editing.id;
        const priceFields = {
            name_en: form.name_en,
            name_ar: form.name_ar,
            brand_name: form.brand_name,
            active_ingredient: form.active_ingredient,
            barcode: form.barcode,
            category: form.category,
            manufacturer: form.manufacturer,
            dosage_form: form.dosage_form,
            strength: form.strength,
            package_size: form.package_size,
            strips_per_box: stripsPerBox,
            tablets_per_strip: tabletsPerStrip,
            purchase_price: pp,
            selling_price: sp,
            min_stock: minStock,
            storage_requirements: form.storage_requirements,
            requires_prescription: form.requires_prescription,
            controlled_class: form.controlled_class,
        };
        let upd: any;
        try {
          upd = await apiRequest<any>(`/api/medicines/${editing.id}`, { method: 'PUT', body: JSON.stringify(priceFields) });
        } catch (err: any) {
          if (err?.code === 'price_change_needs_approval') {
            setPriceApproval({ message: await priceApprovalSentence(err, priceFields), fields: priceFields });
            return;
          }
          throw err;
        }
        notify(lang === 'ar' ? 'تم تحديث بيانات الدواء' : 'Medicine updated successfully');
        if (upd?.warning === 'selling_below_cost') {
          notify(pick('Warning: the selling price is below the purchase cost.', 'تنبيه: سعر البيع أقل من تكلفة الشراء.'), 'info');
        }
      } else {
        // no_barcode_on_pack is the form's own switch, not a column: it becomes barcode_kind (#1737)
        const { no_barcode_on_pack, ...createForm } = form;
        const created = await apiRequest<MedicineItem>('/api/medicines', {
          method: 'POST',
          body: JSON.stringify({
            ...createForm,
            barcode_kind: no_barcode_on_pack ? 'in_store' : 'printed',
            strips_per_box: stripsPerBox,
            tablets_per_strip: tabletsPerStrip,
            purchase_price: pp,
            selling_price: sp,
            min_stock: minStock,
            initial_quantity: initialQty,  // the parsed count, not Number(raw): Number('٢٥') is NaN and JSON sends null
            branch_id: selectedBranchId || branches[0]?.id || 1,
            expiry_date: form.expiry_date || null,
          }),
        });
        savedId = created.id;
        notify(lang === 'ar' ? 'تمت إضافة الدواء والتشغيلة بنجاح' : 'Medicine & initial batch created');
        if ((created as any)?.warning === 'selling_below_cost') {
          notify(pick('Warning: the selling price is below the purchase cost.', 'تنبيه: سعر البيع أقل من تكلفة الشراء.'), 'info');
        }
      }
      // Photo is optional: a failed upload never blocks the medicine itself.
      if (photoData && savedId) {
        try {
          await apiRequest(`/api/medicines/${savedId}/image`, { method: 'PUT', body: JSON.stringify({ data_url: photoData }) });
        } catch (imgErr: any) {
          notify((lang === 'ar' ? 'تم الحفظ لكن الصورة لم تُرفع: ' : 'Saved, but photo failed: ') + imgErr.message, 'info');
        }
      }
      setModalOpen(false);
      load();
    } catch (err: any) {
      notify(err.message, 'error');
    }
    });
  };

  // Latin digits on purpose: the cashier reads the figures off the server's own sentence, and every price in this
  // dialog has to be the same shape as the one the till prints (and as the e2e reads back).
  const figure = (n: number) => n.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });

  // Every figure in this sentence is the server's own: the two prices, the percentage the move is and the limit it
  // broke ride in the refusal as fields. A screen that computes the percentage itself would show one number while the
  // server decides on another, and the server is the one that answers 422. When a field is missing - an older server,
  // a rollback - the sentence keeps its shape and drops the figure rather than inventing one here.
  const priceApprovalSentence = async (err: any, fields: Record<string, any>) => {
    const detail = err?.detail || {};
    if (lang !== 'ar') return String(err?.message || '');
    const oldPrice = detail.old_price != null ? Number(detail.old_price) : null;
    const newPrice = detail.new_price != null ? Number(detail.new_price) : null;
    const pct = detail.pct != null ? Number(detail.pct) : null;
    // the refusal names the limit it broke as `limit_pct`; nothing here reads the setting a second time
    const limit = detail.limit_pct != null ? Number(detail.limit_pct) : null;
    const limitText = limit == null ? 'فوق الحد المسموح للمحل' : `فوق الحد المسموح ${limit}%`;
    if (oldPrice == null || newPrice == null) {
      return `السعر الجديد ${limitText}. أكّد السعر الجديد عشان يتحفظ.`;
    }
    if (pct == null) {
      return `السعر بيتغيّر من ${figure(oldPrice)} ج.م إلى ${figure(newPrice)}، ومفيش نسبة تتقاس بيه، و${limitText}. أكّد السعر الجديد عشان يتحفظ.`;
    }
    return `السعر بيتغيّر من ${figure(oldPrice)} ج.م إلى ${figure(newPrice)}، بنسبة ${Math.abs(pct).toFixed(1)}% ${limitText}. أكّد السعر الجديد عشان يتحفظ.`;
  };

  // the owner's yes to a price past the limit: the same edit, sent with the approval the server named
  const approvePriceChange = () => guard(async () => {
    const pending = priceApproval;
    if (!pending || !editing) return;
    try {
      await apiRequest(`/api/medicines/${editing.id}`, {
        method: 'PUT',
        body: JSON.stringify({ ...pending.fields, allow_large_price_change: true }),
      });
      setPriceApproval(null);
      setModalOpen(false);
      notify(lang === 'ar' ? 'تم حفظ السعر الجديد بعد الموافقة، واتسجل في سجل الأسعار' : 'New price saved with the approval, and recorded in the price history');
      load();
    } catch (err: any) {
      notify(err.message, 'error');
    }
  });

  const handleAddBatch = (e: React.FormEvent) => {
    e.preventDefault();
    if (!batchMed) return;
    const bq = parseCount(batchForm.quantity);
    const bp = parseMoney(batchForm.purchase_price);
    if ('error' in bq) { notify(countErrorText(bq.error, pick), 'error'); return; }
    if ('value' in bq && bq.value < 1) { notify(pick('The quantity must be at least 1.', 'الكمية لازم تكون 1 على الأقل.'), 'error'); return; }
    if (bp === null) { notify(pick('Type the price in digits, like 12.50.', 'اكتب السعر بالأرقام، زي 12.50.'), 'error'); return; }
    const batchQty = 'value' in bq ? bq.value : 0;
    return guard(async () => {
    try {
      await apiRequest('/api/medicines/batches', {
        method: 'POST',
        body: JSON.stringify({
          medicine_id: batchMed.id,
          branch_id: Number(batchForm.branch_id),
          batch_number: batchForm.batch_number,
          expiry_date: batchForm.expiry_date,
          quantity: batchQty,
          purchase_price: bp,
        }),
      });
      notify(lang === 'ar' ? 'تمت إضافة التشغيلة الجديدة' : 'New batch added to inventory');
      setBatchMed(null);
      load();
    } catch (err: any) {
      notify(err.message, 'error');
    }
    });
  };

  const openHistory = async (m: MedicineItem) => {
    setHistoryMed(m);
    try {
      const rows = await apiRequest<any[]>(`/api/medicines/${m.id}/history`);
      setHistoryRows(rows);
    } catch (err: any) {
      notify(err.message, 'error');
    }
  };

  const handleDeactivate = (m: MedicineItem) => {
    if (!confirm(lang === 'ar' ? `هل تريد إيقاف ${m.name_ar}؟` : `Deactivate ${m.name_en}?`)) return;
    return guard(async () => {
    try {
      await apiRequest(`/api/medicines/${m.id}`, { method: 'DELETE' });
      notify(lang === 'ar' ? 'تم إيقاف الصنف' : 'Medicine deactivated', 'info');
      load();
    } catch (err: any) {
      notify(err.message, 'error');
    }
    });
  };

  // the import screen replaces the list (not a modal: a preview can be long); Back returns to the list
  if (showImport) return <CatalogImportPage onBack={() => setShowImport(false)} />;

  return (
    <div className="space-y-5">
      {/* Toolbar */}
      <div className="bg-white rounded-2xl border border-slate-200 p-4 flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2.5 flex-1 min-w-0 basis-full lg:basis-auto">
          <div className="relative flex-1 min-w-[160px]">
            <Search className="w-4 h-4 text-slate-400 absolute start-3.5 top-1/2 -translate-y-1/2" />
            <input aria-label={lang === 'ar' ? 'بحث بالاسم العربي/الإنجليزي، الباركود أو المادة الفعالة...' : 'Search by AR/EN name, barcode, or active ingredient...'}
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder={lang === 'ar' ? 'بحث بالاسم العربي/الإنجليزي، الباركود أو المادة الفعالة...' : 'Search by AR/EN name, barcode, or active ingredient...'}
              className="w-full ps-10 pe-4 py-2 rounded-xl border border-slate-200 text-sm focus:border-teal-600 outline-none"
            />
          </div>
          <select
            aria-label={lang === 'ar' ? 'تصفية بالفئة' : 'Filter by category'}
            value={category}
            onChange={(e) => setCategory(e.target.value)}
            className="px-3 py-2 rounded-xl border border-slate-200 text-sm bg-white"
          >
            {CATEGORIES.map((c) => (
              <option key={c} value={c}>{c === 'All' ? L('كل الفئات', 'All Categories') : categoryLabel(c)}</option>
            ))}
          </select>
          <label className="inline-flex items-center gap-2 text-xs font-semibold text-slate-700 px-3 py-2 rounded-xl bg-amber-50 border border-amber-200 cursor-pointer whitespace-nowrap">
            <input
              type="checkbox"
              checked={lowStockOnly}
              onChange={(e) => setLowStockOnly(e.target.checked)}
              className="rounded text-amber-600"
            />
            {lang === 'ar' ? 'نواقص فقط' : 'Low Stock Only'}
          </label>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            onClick={() => apiDownload('/api/medicines/export/csv', 'medicines_catalog.csv')}
            className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl border border-slate-200 hover:bg-slate-50 text-xs font-semibold cursor-pointer whitespace-nowrap"
          >
            <Download className="w-4 h-4 shrink-0" />
            {t('exportCsv')}
          </button>
          {canManage && (
            <>
              <button
                onClick={openReview}
                className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl border border-amber-200 bg-amber-50 hover:bg-amber-100 text-amber-900 text-xs font-semibold cursor-pointer whitespace-nowrap"
              >
                <AlertTriangle className="w-4 h-4 shrink-0" />
                {pick('Review barcodes', 'مراجعة الباركود')}
              </button>
              <button
                onClick={() => setShowImport(true)}
                className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl border border-teal-200 bg-teal-50 hover:bg-teal-100 text-teal-800 text-xs font-semibold cursor-pointer whitespace-nowrap"
              >
                <FileSpreadsheet className="w-4 h-4 shrink-0" />
                {pick('Import catalog & prices', 'استيراد الكتالوج والأسعار')}
              </button>
              <button
                onClick={openNew}
                className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-teal-700 hover:bg-teal-800 text-white text-xs font-semibold cursor-pointer whitespace-nowrap"
              >
                <Plus className="w-4 h-4 shrink-0" />
                {lang === 'ar' ? 'إضافة دواء' : 'Add Medicine'}
              </button>
            </>
          )}
        </div>
      </div>

      {/* Medicines Table */}
      <div className="bg-white rounded-2xl border border-slate-200 overflow-hidden">
        <div className="overflow-x-auto">
          {/* Seven columns, and the table is wider than its card below 1280 in both languages (802px in Arabic and
              885px in English against a 718px card at 1024, measured after the Arabic face loads). The card is the
              scroll container, so the row actions stay reachable and the page itself never scrolls sideways. */}
          <table className="w-full text-sm">
            <thead className="bg-slate-50 text-xs text-slate-500 uppercase border-b border-slate-200">
              <tr>
                <th className="px-1 xl:px-4 py-3 text-start">{lang === 'ar' ? 'الدواء / المادة الفعالة' : 'Medicine / Active Ingredient'}</th>
                <th className="px-1 xl:px-4 py-3 text-start">{lang === 'ar' ? 'الباركود والفئة' : 'Barcode & Category'}</th>
                <th className="px-1 xl:px-4 py-3 text-start">{lang === 'ar' ? 'الشكل والتركيز' : 'Form & Strength'}</th>
                <th className="px-1 xl:px-4 py-3 text-end">{lang === 'ar' ? 'الشراء / البيع' : 'Buy / Sell (EGP)'}</th>
                <th className="px-1 xl:px-4 py-3 text-center">{lang === 'ar' ? 'الرصيد المتاح' : 'Available Stock'}</th>
                {/* the date and batch below cannot break: at 1024 the Arabic date needs 72px of column, and
                    without a floor the table squeezes it and clips the last digit */}
                <th className="px-1 xl:px-4 py-3 text-start min-w-[72px]">{lang === 'ar' ? 'أقرب صلاحية (FEFO)' : 'Next Expiry (FEFO)'}</th>
                {/* the row's buttons stay in view while the card scrolls sideways: at 1024 in English the
                    table is wider than the card, and a pharmacist must not have to scroll to find delete (#1557) */}
                <th className="px-1 xl:px-4 py-3 text-end sticky end-0 z-10 bg-slate-50 border-s border-slate-200 shadow-[-6px_0_10px_-6px_rgba(15,23,42,0.18)]">{t('actions')}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {medicines.map((m) => (
                <tr key={m.id} className="hover:bg-slate-50/70">
                  <td className="px-1 xl:px-4 py-3">
                    <div className="flex items-center gap-2">
                      <MedImage src={m.image_url} name={m.name_en} size={40} />
                      <span className="font-bold text-slate-900">{pick(m.name_en, m.name_ar)}</span>
                      {m.requires_prescription && (
                        <span className="px-1.5 py-0.5 rounded bg-rose-100 text-rose-700 text-[10px] font-bold">Rx</span>
                      )}
                    </div>
                    <div className="text-xs text-slate-500">{na(m.active_ingredient)} • {na(m.manufacturer)}</div>
                    <div className="text-[11px] text-slate-400">{na(lang === 'ar' ? m.name_en : m.name_ar)}</div>
                  </td>
                  <td className="px-1 xl:px-4 py-3">
                    <div className="font-mono text-xs text-slate-700 break-all">{na(m.barcode)}</div>
                    <span className="inline-block mt-0.5 px-2 py-0.5 rounded-full bg-slate-100 text-slate-600 text-[11px] font-medium">
                      {na(categoryLabel(m.category))}
                    </span>
                  </td>
                  <td className="px-1 xl:px-4 py-3 text-xs text-slate-700">
                    <div className="font-semibold">{na(m.dosage_form)} • {na(m.strength)}</div>
                    <div className="text-slate-400">{na(m.package_size)}</div>
                  </td>
                  <td className="px-1 xl:px-4 py-3 text-end">
                    <div className="font-bold text-teal-700">{money(m.selling_price)}</div>
                    <div className="text-[11px] text-slate-500" title={pick('Official public price', 'سعر الجمهور الرسمي')}>
                      {pick('Official', 'جمهور')}: {m.official_price == null ? na(null) : money(m.official_price)}
                    </div>
                    {m.purchase_price !== undefined && (
                      <div className="text-[11px] text-slate-400">
                        {money(m.purchase_price)} ({formatPct(m.margin_percent, lang)})
                      </div>
                    )}
                  </td>
                  <td className="px-1 xl:px-4 py-3 text-center">
                    <span
                      data-testid={`availability-${m.id}`}
                      className={`inline-flex items-center gap-1 px-2 xl:px-2.5 py-1 rounded-full text-xs font-bold ${
                        availabilityTone(m) === 'out'
                          ? 'bg-rose-100 text-rose-700'
                          : availabilityTone(m) === 'low'
                          ? 'bg-amber-100 text-amber-800'
                          : 'bg-emerald-100 text-emerald-800'
                      }`}
                    >
                      {availabilityQty(m, lang, (n) => formatNum(n, lang))}
                    </span>
                    {m.expired_quantity > 0 && (
                      <div className="text-[10px] text-rose-600 font-semibold mt-0.5">
                        +{formatNum(m.expired_quantity, lang)} {lang === 'ar' ? 'منتهي' : 'expired'}
                      </div>
                    )}
                  </td>
                  <td className="px-1 xl:px-4 py-3 text-xs">
                    {m.nearest_expiry ? (
                      <div>
                        <div className={`font-semibold ${m.is_near_expiry ? 'text-amber-700' : 'text-slate-700'}`}>
                          {formatDate(m.nearest_expiry, lang)}
                        </div>
                        <div className="text-[11px] text-slate-400 font-mono break-all">{m.nearest_batch_number}</div>
                      </div>
                    ) : (
                      <span className="text-rose-600 font-semibold">{lang === 'ar' ? 'نفد المخزون' : 'No active batch'}</span>
                    )}
                  </td>
                  <td className="px-1 xl:px-4 py-3 text-end sticky end-0 z-10 bg-white border-s border-slate-200">
                    <div className="inline-flex items-center gap-0.5 xl:gap-1">
                      <button
                        onClick={() => openHistory(m)}
                        title={pick('History & Batches', 'السجل والتشغيلات')}
                        className="p-0.5 xl:p-1.5 rounded-lg hover:bg-slate-100 text-slate-600 cursor-pointer"
                      >
                        <History className="w-4 h-4" />
                      </button>
                      {canManage && (
                        <>
                          <button
                            onClick={() => {
                              setBatchMed(m);
                              setBatchForm({
                                branch_id: selectedBranchId || branches[0]?.id || 1,
                                // never generated: the lot printed on the pack is what a recall looks up (#1462)
                                batch_number: '',
                                expiry_date: localIsoDate(new Date(Date.now() + 365 * 86400000)),
                                quantity: '30',
                                purchase_price: String(m.purchase_price),
                              });
                            }}
                            title={pick('Add Batch', 'إضافة تشغيلة')}
                            className="p-1.5 rounded-lg hover:bg-teal-50 text-teal-700 cursor-pointer"
                          >
                            <PackagePlus className="w-4 h-4" />
                          </button>
                          <button
                            onClick={() => openEdit(m)}
                            title={t('edit')}
                            className="p-1.5 rounded-lg hover:bg-blue-50 text-blue-600 cursor-pointer"
                          >
                            <Edit3 className="w-4 h-4" />
                          </button>
                          {hasAnyRole(user?.role, ['admin', 'pharmacist', 'inventory_manager']) && (
                            <button
                              onClick={() => handleDeactivate(m)}
                              title={t('delete')}
                              className="p-1.5 rounded-lg hover:bg-rose-50 text-rose-600 cursor-pointer"
                            >
                              <Trash2 className="w-4 h-4" />
                            </button>
                          )}
                        </>
                      )}
                    </div>
                  </td>
                </tr>
              ))}
              {!loading && medicines.length === 0 && (
                <tr>
                  <td colSpan={7} className="px-4 py-10 text-center text-slate-400 text-sm">
                    {search.trim() !== '' || category !== 'All' || lowStockOnly ? (
                      L('لا توجد أدوية مطابقة للبحث', 'No medicines match your filter criteria.')
                    ) : (
                      <div className="flex flex-col items-center gap-3 py-2">
                        <p className="text-slate-600 font-medium">
                          {L('لا توجد أدوية بعد. ضيف أول دوا أو استورد ملف CSV', 'No medicines yet. Add your first medicine or import a CSV.')}
                        </p>
                        {canManage && (
                          <div className="flex flex-wrap items-center justify-center gap-2">
                            <button
                              type="button"
                              onClick={openNew}
                              className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-teal-700 hover:bg-teal-800 text-white text-xs font-semibold cursor-pointer"
                            >
                              <Plus className="w-4 h-4" />
                              {L('إضافة دواء', 'Add Medicine')}
                            </button>
                            <button
                              type="button"
                              onClick={() => setShowImport(true)}
                              className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl border border-slate-200 hover:bg-slate-50 text-slate-700 text-xs font-semibold cursor-pointer"
                            >
                              <Upload className="w-4 h-4" />
                              {t('importCsv')}
                            </button>
                          </div>
                        )}
                      </div>
                    )}
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
        {medicines.length > 0 && (
          <div className="flex items-center justify-between gap-3 border-t border-slate-100 px-4 py-3 text-sm text-slate-600" data-testid="medicines-pager">
            <span>
              {lang === 'ar'
                ? `عرض ${formatNum(medicines.length, lang)} من ${formatNum(Math.max(total, medicines.length), lang)}`
                : `Showing ${medicines.length} of ${Math.max(total, medicines.length)}`}
            </span>
            {medicines.length < total && (
              <button
                type="button"
                onClick={loadMore}
                disabled={loadingMore}
                className="rounded-xl bg-emerald-600 px-4 py-2 font-semibold text-white hover:bg-emerald-700 disabled:opacity-60"
              >
                {loadingMore ? (lang === 'ar' ? 'جاري التحميل...' : 'Loading...') : (lang === 'ar' ? 'عرض المزيد' : 'Load more')}
              </button>
            )}
          </div>
        )}
      </div>

      {/* Add / Edit Medicine Modal */}
      {reviewOpen && (
        <div className="fixed inset-0 z-50 bg-black/40 flex items-center justify-center p-4">
          <DialogBox onClose={() => setReviewOpen(false)} labelledBy="barcode-review-title"
            className="bg-white rounded-2xl w-full max-w-2xl max-h-[80vh] flex flex-col">
            <div className="flex items-center justify-between p-4 border-b border-slate-200">
              <div>
                <h3 id="barcode-review-title" className="font-bold text-slate-800">{pick('Barcodes to review', 'باركودات تحتاج مراجعة')}</h3>
                <p className="text-xs text-slate-500 mt-0.5">
                  {pick(`${review?.count ?? 0} medicine(s) whose barcode fails the GS1 check digit`,
                    `${review?.count ?? 0} دواء باركوده مش مطابق لرقم التحقق (GS1)`)}
                </p>
              </div>
              <button onClick={() => setReviewOpen(false)} className="text-slate-500 hover:text-slate-700 cursor-pointer">
                <X className="w-5 h-5" />
              </button>
            </div>
            <div className="overflow-y-auto p-4 space-y-2">
              {review === null && <div className="text-sm text-slate-500">{pick('Loading...', 'بيتحمّل...')}</div>}
              {review?.count === 0 && (
                <div className="text-sm text-slate-600">
                  {pick('Nothing to review: every barcode carries a valid check digit.',
                    'لا يوجد شيء للمراجعة: كل الباركودات مطابقة.')}
                </div>
              )}
              {review?.medicines?.map((m) => (
                <div key={m.id} className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-200 p-3">
                  <div className="min-w-0">
                    <div className="text-sm font-semibold text-slate-800 truncate">{lang === 'ar' ? (m.name_ar || m.name_en) : m.name_en}</div>
                    <div className="font-mono text-xs text-slate-600 break-all">{m.barcode}</div>
                  </div>
                  <div className="flex items-center gap-2">
                    <button
                      onClick={() => resolveBarcode(m.id, 'kept')}
                      className="px-3 py-1.5 rounded-lg border border-slate-200 hover:bg-slate-50 text-xs font-semibold cursor-pointer"
                    >
                      {pick('Keep it', 'احتفظ بيه')}
                    </button>
                    <button
                      onClick={() => resolveBarcode(m.id, 'replaced')}
                      className="px-3 py-1.5 rounded-lg bg-teal-700 hover:bg-teal-800 text-white text-xs font-semibold cursor-pointer"
                    >
                      {pick('Replace with in-store', 'بدّله بكود داخلي')}
                    </button>
                  </div>
                </div>
              ))}
            </div>
          </DialogBox>
        </div>
      )}

      {modalOpen && (
        <div className="fixed inset-0 bg-slate-900/50 z-50 flex items-center justify-center p-4">
          <div className="bg-white rounded-3xl w-full max-w-2xl max-h-[90vh] flex flex-col shadow-2xl">
            <div className="flex items-center justify-between px-6 pt-6 pb-4 shrink-0">
              <h3 className="text-lg font-bold">
                {editing ? (lang === 'ar' ? 'تعديل بيانات الدواء' : 'Edit Medicine') : (lang === 'ar' ? 'إضافة دواء جديد' : 'Add New Medicine')}
              </h3>
              <button onClick={() => setModalOpen(false)} className="p-1.5 rounded-lg hover:bg-slate-100"><X className="w-5 h-5" /></button>
            </div>
            {/* The panel keeps its header and actions on screen and scrolls only the fields, so the save/cancel
                buttons never sit below the viewport bottom at 1366x768 (#1557). */}
            <form onSubmit={handleSave} className="flex flex-col min-h-0 flex-1">
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3.5 text-sm overflow-y-auto min-h-0 px-6 pb-4">
              {!editing && (
                <ScanBox
                  lang={lang}
                  current={{
                    name: form.name_en,
                    nameAr: form.name_ar,
                    active: form.active_ingredient,
                    strength: form.strength,
                    qty: form.package_size,
                  }}
                  // The scan fills empty fields only: a value the pharmacist typed is never replaced by OCR (#1738).
                  onResult={(r) => setForm((f) => fillEmpty(f, r))}
                />
              )}
              <div className="sm:col-span-2 flex items-center gap-3 p-3 rounded-2xl bg-slate-50 border border-dashed border-slate-300">
                {photoData ? (
                  <img src={photoData} alt="" className="w-16 h-16 rounded-lg object-contain bg-white border border-slate-200" />
                ) : (
                  <MedImage src={editing?.image_url} name={form.name_en || '?'} size={64} />
                )}
                <div className="flex-1">
                  <div className="text-xs font-semibold text-slate-700">{lang === 'ar' ? 'صورة العلبة (اختياري)' : 'Box photo (optional)'}</div>
                  <div className="text-[11px] text-slate-400">{lang === 'ar' ? 'بتتصغّر تلقائياً. تقدر تتخطاها وتضيفها بعدين.' : 'Resized automatically. You can skip it and add it later.'}</div>
                </div>
                <input
                  ref={photoRef}
                  type="file"
                  accept="image/*"
                  capture="environment"
                  className="hidden"
                  onChange={async (e) => {
                    const f = e.target.files?.[0];
                    if (!f) return;
                    try {
                      setPhotoData(await shrinkImage(f));
                    } catch {
                      notify(lang === 'ar' ? 'تعذّر قراءة الصورة' : 'Could not read the image', 'error');
                    }
                    e.target.value = '';
                  }}
                />
                <button type="button" onClick={() => photoRef.current?.click()} className="px-3 py-2 rounded-xl bg-teal-700 text-white text-xs font-bold cursor-pointer">
                  {lang === 'ar' ? 'اختر / صوّر' : 'Choose / Take photo'}
                </button>
                {(photoData || editing?.image_url) && (
                  <button
                    type="button"
                    onClick={() => {
                      if (photoData) {
                        setPhotoData(null);
                        return;
                      }
                      return guard(async () => {
                      try {
                        await apiRequest(`/api/medicines/${editing!.id}/image`, { method: 'DELETE' });
                        setEditing({ ...editing!, image_url: '' } as any);
                        notify(lang === 'ar' ? 'تم حذف الصورة' : 'Photo removed');
                        load();
                      } catch (err: any) {
                        notify(err.message, 'error');
                      }
                      });
                    }}
                    className="px-3 py-2 rounded-xl bg-red-50 text-red-700 border border-red-200 text-xs font-bold cursor-pointer"
                  >
                    {lang === 'ar' ? 'حذف الصورة' : 'Remove photo'}
                  </button>
                )}
              </div>
              <div>
                <label className="text-xs font-semibold text-slate-600">{pick('English Name *', 'الاسم بالإنجليزية *')}</label>
                <input required value={form.name_en} onChange={(e) => setForm({ ...form, name_en: e.target.value })} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200" />
              </div>
              <div>
                <label className="text-xs font-semibold text-slate-600">الاسم بالعربية *</label>
                <input required value={form.name_ar} onChange={(e) => setForm({ ...form, name_ar: e.target.value })} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200" />
              </div>
              <div>
                <label className="text-xs font-semibold text-slate-600">{pick('Active Ingredient', 'المادة الفعالة')}</label>
                <input value={form.active_ingredient} onChange={(e) => setForm({ ...form, active_ingredient: e.target.value })} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200" />
              </div>
              <div>
                <label className="text-xs font-semibold text-slate-600">{pick('Barcode *', 'الباركود *')}</label>
                <div className="flex items-start gap-2">
                  <input aria-label={form.no_barcode_on_pack ? pick('Generated in-store code', 'هيتولّد كود داخلي') : ''} required={!form.no_barcode_on_pack} disabled={form.no_barcode_on_pack} data-testid="medicine-barcode"
                    value={form.barcode} onChange={(e) => setForm({ ...form, barcode: e.target.value })}
                    placeholder={form.no_barcode_on_pack ? pick('Generated in-store code', 'هيتولّد كود داخلي') : ''}
                    className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200 font-mono disabled:bg-slate-100" />
                  <button type="button" data-testid="mint-in-store-barcode" onClick={() => setForm({ ...form, barcode: internalEan13() })}
                    className="mt-1 shrink-0 rounded-xl border border-slate-200 px-3 py-2 text-xs font-bold text-slate-700">
                    {pick('In-store code', 'كود داخلي')}
                  </button>
                </div>
                <label className="mt-1 flex items-center gap-2 text-xs text-slate-600">
                  <input type="checkbox" data-testid="no-barcode-on-pack" checked={form.no_barcode_on_pack}
                    onChange={(e) => setForm({ ...form, no_barcode_on_pack: e.target.checked, barcode: e.target.checked ? '' : form.barcode })} />
                  {pick('No barcode on the pack (generate an in-store one)', 'مفيش باركود على العلبة (يتولّد كود داخلي)')}
                </label>
                <p className="mt-1 text-[11px] text-slate-500">
                  {pick("Scan the barcode printed on the pack. Only a product with none takes a shop code, and that code is not the pack's number: no supplier and no recall will know it.",
                    'امسح الباركود اللي على العلبة. المنتج اللي ملوش باركود بياخد كود المتجر، والكود ده مش رقم العلبة: لا المورد ولا أي استدعاء هيعرفه.')}
                </p>
              </div>
              <div>
                <label className="text-xs font-semibold text-slate-600">{pick('Brand Name', 'الاسم التجاري')}</label>
                <input value={form.brand_name} onChange={(e) => setForm({ ...form, brand_name: e.target.value })} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200" />
              </div>
              <div>
                <label className="text-xs font-semibold text-slate-600">{pick('Manufacturer', 'الشركة المصنعة')}</label>
                <input value={form.manufacturer} onChange={(e) => setForm({ ...form, manufacturer: e.target.value })} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200" />
              </div>
              <div>
                <label className="text-xs font-semibold text-slate-600">{pick('Category', 'التصنيف')}</label>
                <select value={form.category} onChange={(e) => setForm({ ...form, category: e.target.value })} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200 bg-white">
                  {CATEGORIES.filter((c) => c !== 'All').map((c) => <option key={c} value={c}>{categoryLabel(c)}</option>)}
                </select>
              </div>
              <div>
                <label className="text-xs font-semibold text-slate-600">{pick('Dosage Form', 'الشكل الدوائي')}</label>
                <select value={form.dosage_form} onChange={(e) => setForm({ ...form, dosage_form: e.target.value })} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200 bg-white">
                  {DOSAGE_FORMS.map((d) => <option key={d} value={d}>{d}</option>)}
                </select>
              </div>
              <div>
                <label className="text-xs font-semibold text-slate-600">{pick('Strength', 'التركيز')}</label>
                <input aria-label={pick('e.g. 500mg', 'مثال: 500 مجم')} value={form.strength} onChange={(e) => setForm({ ...form, strength: e.target.value })} placeholder={pick('e.g. 500mg', 'مثال: 500 مجم')} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200" />
              </div>
              <div>
                <label className="text-xs font-semibold text-slate-600">{pick('Package Size', 'حجم العبوة')}</label>
                <input aria-label={pick('e.g. 20 Tablets', 'مثال: 20 قرص')} value={form.package_size} onChange={(e) => setForm({ ...form, package_size: e.target.value })} placeholder={pick('e.g. 20 Tablets', 'مثال: 20 قرص')} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200" />
              </div>
              <div>
                <label className="text-xs font-semibold text-slate-600">{lang === 'ar' ? 'عدد الأشرطة في العلبة' : 'Strips per box'}</label>
                <input type="text" inputMode="numeric" dir="ltr" value={form.strips_per_box} onChange={(e) => setForm({ ...form, strips_per_box: e.target.value })} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200" />
              </div>
              <div>
                <label className="text-xs font-semibold text-slate-600">{lang === 'ar' ? 'عدد الأقراص في الشريط (أو في العلبة لو شريط واحد)' : 'Tablets per strip (per box if 1 strip)'}</label>
                <input type="text" inputMode="numeric" dir="ltr" value={form.tablets_per_strip} onChange={(e) => setForm({ ...form, tablets_per_strip: e.target.value })} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200" />
              </div>
              <div>
                <label className="text-xs font-semibold text-slate-600">{pick('Purchase Price (EGP) *', 'سعر الشراء (ج.م) *')}</label>
                <input type="text" inputMode="decimal" dir="ltr" required value={form.purchase_price} onChange={(e) => setForm({ ...form, purchase_price: e.target.value })} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200" />
              </div>
              <div>
                <label className="text-xs font-semibold text-slate-600">{pick('Selling Price (EGP) *', 'سعر البيع (ج.م) *')}</label>
                <input type="text" inputMode="decimal" dir="ltr" required value={form.selling_price} onChange={(e) => setForm({ ...form, selling_price: e.target.value })} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200" />
              </div>
              <div>
                <label className="text-xs font-semibold text-slate-600">{pick('Min Stock Threshold', 'حد المخزون الأدنى')}</label>
                <input type="text" inputMode="numeric" dir="ltr" value={form.min_stock} onChange={(e) => setForm({ ...form, min_stock: e.target.value })} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200" />
              </div>
              <div>
                <label className="text-xs font-semibold text-slate-600">{pick('Storage Requirements', 'ظروف التخزين')}</label>
                <input value={form.storage_requirements} onChange={(e) => setForm({ ...form, storage_requirements: e.target.value })} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200" />
              </div>
              <div className="sm:col-span-2">
                <label className="inline-flex items-center gap-2 text-xs font-semibold text-slate-700 cursor-pointer">
                  <input type="checkbox" checked={form.requires_prescription} onChange={(e) => setForm({ ...form, requires_prescription: e.target.checked })} />
                  <ShieldAlert className="w-4 h-4 text-rose-600" />
                  {t('rxRequired')}
                </label>
                <label className="flex items-center gap-2 mt-2 text-xs font-semibold text-slate-700">
                  {lang === 'ar' ? 'دواء مخدر / مؤثر عقلياً (يُسجَّل في دفتر المخدرات)' : 'Controlled drug (kept in the controlled register)'}
                  <select value={form.controlled_class} onChange={(e) => setForm({ ...form, controlled_class: e.target.value })} className="px-2 py-1 rounded-lg border border-slate-200 text-xs font-normal">
                    <option value="">{lang === 'ar' ? 'لا' : 'No'}</option>
                    <option value="narcotic">{lang === 'ar' ? 'مخدر' : 'Narcotic'}</option>
                    <option value="psychotropic">{lang === 'ar' ? 'مؤثر عقلي' : 'Psychotropic'}</option>
                  </select>
                </label>
              </div>

              {!editing && (
                <>
                  <div className="sm:col-span-2 pt-2 border-t border-slate-100 text-xs font-bold text-teal-700">
                    {lang === 'ar' ? 'بيانات التشغيلة الافتتاحية' : 'Initial Opening Stock Batch'}
                  </div>
                  <div>
                    <label className="text-xs font-semibold text-slate-600">{pick('Opening Qty', 'الكمية الافتتاحية')}</label>
                    <input type="text" inputMode="numeric" dir="ltr" value={form.initial_quantity} onChange={(e) => setForm({ ...form, initial_quantity: e.target.value })} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200" />
                  </div>
                  <div>
                    <label className="text-xs font-semibold text-slate-600">{pick('Batch Number *', 'رقم التشغيلة *')}</label>
                    <input data-testid="batch-number" value={form.batch_number} onChange={(e) => setForm({ ...form, batch_number: e.target.value })} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200 font-mono" />
                    <p className="text-[11px] text-slate-500 mt-1">{pick('The number printed on the pack. It is the lot a recall looks up.', 'الرقم المطبوع على العبوة، وهو نفس الرقم اللي بيتم عليه الاستدعاء.')}</p>
                  </div>
                  <div className="sm:col-span-2">
                    <label className="text-xs font-semibold text-slate-600">{pick('Expiry Date', 'تاريخ الصلاحية')}</label>
                    <DateField value={form.expiry_date} onChange={(v) => setForm({ ...form, expiry_date: v })} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200" />
                  </div>
                </>
              )}

              </div>
              <div className="flex justify-end gap-2 px-6 py-4 border-t border-slate-100 bg-white shrink-0">
                <button type="button" onClick={() => setModalOpen(false)} className="px-4 py-2 rounded-xl border border-slate-200 text-xs font-semibold cursor-pointer">{t('cancel')}</button>
                <button type="submit" className="px-5 py-2 rounded-xl bg-teal-700 text-white text-xs font-semibold hover:bg-teal-800 cursor-pointer">{t('save')}</button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Add Batch Modal */}
      {batchMed && (
        <div className="fixed inset-0 bg-slate-900/50 z-50 flex items-center justify-center p-4">
          <div className="bg-white rounded-3xl w-full max-w-md p-6 shadow-2xl">
            <div className="flex items-center justify-between mb-4">
              <h3 className="font-bold text-slate-900">
                {lang === 'ar' ? `إضافة تشغيلة — ${batchMed.name_ar}` : `Add Batch — ${batchMed.name_en}`}
              </h3>
              <button onClick={() => setBatchMed(null)} className="p-1.5 rounded-lg hover:bg-slate-100"><X className="w-5 h-5" /></button>
            </div>
            <form onSubmit={handleAddBatch} className="space-y-3 text-sm">
              <div>
                <label className="text-xs font-semibold text-slate-600">{pick('Branch', 'الفرع')}</label>
                <select value={batchForm.branch_id} onChange={(e) => setBatchForm({ ...batchForm, branch_id: num(e) })} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200 bg-white">
                  {branches.map((b) => <option key={b.id} value={b.id}>{pick(b.name_en, b.name_ar)}</option>)}
                </select>
              </div>
              <div>
                <label className="text-xs font-semibold text-slate-600">{pick('Batch Number *', 'رقم التشغيلة *')}</label>
                <input data-testid="batch-number" required value={batchForm.batch_number} onChange={(e) => setBatchForm({ ...batchForm, batch_number: e.target.value })} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200 font-mono" />
                <p className="text-[11px] text-slate-500 mt-1">{pick('The number printed on the pack. It is the lot a recall looks up.', 'الرقم المطبوع على العبوة، وهو نفس الرقم اللي بيتم عليه الاستدعاء.')}</p>
              </div>
              <div>
                <label className="text-xs font-semibold text-slate-600">{pick('Expiry Date *', 'تاريخ الانتهاء *')}</label>
                <DateField required value={batchForm.expiry_date} onChange={(v) => setBatchForm({ ...batchForm, expiry_date: v })} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200" />
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="text-xs font-semibold text-slate-600">{pick('Quantity *', 'الكمية *')}</label>
                  <input required type="text" inputMode="numeric" dir="ltr" value={batchForm.quantity} onChange={(e) => setBatchForm({ ...batchForm, quantity: e.target.value })} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200" />
                </div>
                <div>
                  <label className="text-xs font-semibold text-slate-600">{pick('Unit Cost (EGP)', 'سعر الوحدة (ج.م)')}</label>
                  <input required type="text" inputMode="decimal" dir="ltr" value={batchForm.purchase_price} onChange={(e) => setBatchForm({ ...batchForm, purchase_price: e.target.value })} className="w-full mt-1 px-3 py-2 rounded-xl border border-slate-200" />
                </div>
              </div>
              <div className="flex justify-end gap-2 pt-3">
                <button type="button" onClick={() => setBatchMed(null)} className="px-4 py-2 rounded-xl border border-slate-200 text-xs font-semibold cursor-pointer">{t('cancel')}</button>
                <button type="submit" className="px-5 py-2 rounded-xl bg-teal-700 text-white text-xs font-semibold cursor-pointer">{t('save')}</button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Medicine Detail & History Modal */}
      {historyMed && (
        <div className="fixed inset-0 bg-slate-900/50 z-50 flex items-center justify-center p-4">
          <div className="bg-white rounded-3xl w-full max-w-2xl max-h-[85vh] overflow-y-auto p-6 shadow-2xl space-y-5">
            <div className="flex items-center justify-between">
              <div>
                <h3 className="font-bold text-lg text-slate-900">{pick(historyMed.name_en, historyMed.name_ar)}</h3>
                <p className="text-xs text-slate-500">{historyMed.active_ingredient} • {historyMed.storage_requirements}</p>
                <p className="text-xs text-slate-600 mt-1">
                  {pick('Official price', 'سعر الجمهور')}: <span className="font-bold">{historyMed.official_price == null ? na(null) : money(historyMed.official_price)}</span>
                  {' • '}
                  {pick('Selling price', 'سعر البيع')}: <span className="font-bold">{money(historyMed.selling_price)}</span>
                </p>
              </div>
              <button onClick={() => setHistoryMed(null)} className="p-1.5 rounded-lg hover:bg-slate-100"><X className="w-5 h-5" /></button>
            </div>

            <div>
              <h4 className="text-xs font-bold text-slate-500 uppercase mb-2">{lang === 'ar' ? 'التشغيلات الحالية (FEFO)' : 'Batches (FEFO Order)'}</h4>
              <div className="space-y-1.5">
                {historyMed.batches.map((b) => (
                  <div key={b.id} className="flex items-center justify-between p-2.5 rounded-xl bg-slate-50 text-xs">
                    <div>
                      <span className="font-mono font-bold">{b.batch_number}</span> • {pick(b.branch_name_en, b.branch_name_ar)}
                    </div>
                    <div className="flex items-center gap-3">
                      <span className={b.days_left <= 0 ? 'text-rose-600 font-bold' : b.days_left <= 60 ? 'text-amber-700 font-bold' : 'text-slate-600'}>
                        {lang === 'ar'
                          ? <>الصلاحية: <span dir="ltr">{formatDate(b.expiry_date, lang)}</span> ({b.days_left <= 0 ? `منذ ${arCountPhrase(Math.abs(b.days_left), AR_DAYS, (n) => formatNum(n, lang))}` : `باقي ${arCountPhrase(b.days_left, AR_DAYS, (n) => formatNum(n, lang))}`})</>
                          : <>Exp: {b.expiry_date} ({b.days_left}d)</>}
                      </span>
                      <span className="font-bold px-2 py-0.5 rounded bg-white border border-slate-200">{lang === 'ar' ? `الكمية: ${formatNum(b.quantity, lang)}` : `Qty: ${b.quantity}`}</span>
                    </div>
                  </div>
                ))}
              </div>
            </div>

            {canManage && (
              <div>
                <h4 className="text-xs font-bold text-slate-500 uppercase mb-2">{pick('Price history (imports)', 'سجل الأسعار (الاستيراد)')}</h4>
                <PriceHistoryList medicineId={historyMed.id} />
              </div>
            )}

            <div>
              <h4 className="text-xs font-bold text-slate-500 uppercase mb-2">{lang === 'ar' ? 'سجل الحركات' : 'Stock Movement History'}</h4>
              <div className="space-y-1.5 max-h-60 overflow-y-auto">
                {historyRows.map((mv) => (
                  <div key={mv.id} className="flex items-center justify-between p-2.5 rounded-xl border border-slate-100 text-xs">
                    <div>
                      <span className="font-semibold uppercase text-slate-700">{lang === 'ar' ? movementTypeLabel(mv.movement_type, lang) : mv.movement_type}</span> — {mv.reason}
                      <div className="text-[11px] text-slate-400">{mv.user_name} • {formatDate(mv.created_at, lang, true)}</div>
                    </div>
                    <span className={`font-bold ${mv.quantity_change >= 0 ? 'text-emerald-700' : 'text-rose-600'}`}>
                      {lang === 'ar' ? (mv.quantity_change > 0 ? `+${formatNum(mv.quantity_change, lang)}` : formatNum(mv.quantity_change, lang)) : (mv.quantity_change > 0 ? `+${mv.quantity_change}` : mv.quantity_change)}
                      <span className="ms-1 text-[10px] font-normal text-slate-500">{mv.unit === 'tablet' ? pick('tablets', 'أقراص') : pick('units', 'وحدات')}</span>
                    </span>
                  </div>
                ))}
                {historyRows.length === 0 && <div className="text-xs text-slate-400">{pick('No recorded movements yet.', 'لا توجد حركات مسجلة.')}</div>}
              </div>
            </div>
          </div>
        </div>
      )}

      {priceApproval && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4">
          <DialogBox onClose={() => setPriceApproval(null)} labelledBy="price-approval-title"
            className="w-full max-w-md rounded-xl bg-white p-5 shadow-xl">
            <h3 id="price-approval-title" className="text-lg font-bold text-slate-800 mb-2">{pick('Confirm a selling price above the limit', 'تأكيد سعر بيع فوق الحد')}</h3>
            <p className="w-full text-start text-sm leading-relaxed text-slate-700 mb-3">{priceApproval.message}</p>
            {/* what happens, not who decides: the amber line below says whose call it is, once, and the paragraph
                used to repeat it, and told a cashier an approval they cannot give would be recorded under their name */}
            <p className="w-full text-start text-xs leading-relaxed text-slate-500 mb-4">
              {canApprovePriceChange
                ? pick('This is an exception: an ordinary price edit saves without approval. Approving it is recorded in the price history under your name.',
                  'ده استثناء: تعديل السعر العادي بيتحفظ من غير موافقة. لو وافقت، ده بيتسجل في سجل الأسعار باسمك.')
                : pick('This is an exception: an ordinary price edit saves without approval.',
                  'ده استثناء: تعديل السعر العادي بيتحفظ من غير موافقة.')}
            </p>
            {!canApprovePriceChange && (
              <p className="w-full text-start rounded-lg bg-amber-50 px-3 py-2 mb-4 text-sm font-semibold leading-relaxed text-amber-800">
                {pick("Approving a price above the limit is the owner's call. Ask the owner.",
                  'السعر الجديد محتاج موافقة المالك. كلّمه.')}
              </p>
            )}
            <div className="flex justify-end gap-2">
              <button type="button" onClick={() => setPriceApproval(null)}
                className="px-4 py-2 rounded-lg border border-slate-200 text-sm font-semibold text-slate-600 hover:bg-slate-50">
                {pick('Cancel', 'إلغاء')}
              </button>
              {canApprovePriceChange && (
                <button type="button" onClick={approvePriceChange}
                  className="px-4 py-2 rounded-lg bg-emerald-600 text-white text-sm font-semibold hover:bg-emerald-700">
                  {pick('Approve the new price', 'أوافق على السعر الجديد')}
                </button>
              )}
            </div>
          </DialogBox>
        </div>
      )}
    </div>
  );
};
