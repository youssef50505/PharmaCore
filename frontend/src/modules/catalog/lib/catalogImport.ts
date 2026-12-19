import { apiRequest } from '@/shared/api/api';
import { isOwnerRole } from '@/shared/lib/roles';

/** Catalog import and official price list: types, API calls and display tables for the import screen.
 *  Backend contract: docs/architecture/catalog-import.md (`/api/catalog/import/...`). */

export type ImportKind = 'catalog' | 'price-list';

export type PlanAction = 'error' | 'conflict' | 'unmatched' | 'held' | 'update' | 'create' | 'unchanged';

export interface ImportOptionsState {
  overwrite: boolean;
  generate_missing_barcodes: boolean;
  allow_large_price_changes: boolean;
  max_price_change_pct: number;
  add_stock_to_existing: boolean;
}

export const DEFAULT_OPTIONS: ImportOptionsState = {
  overwrite: false,
  generate_missing_barcodes: false,
  allow_large_price_changes: false,
  max_price_change_pct: 50,
  add_stock_to_existing: false,
};

export interface ImportIssue {
  code: string;
  field: string;
  message: string;
  level: 'error' | 'warning';
  /** The offending value, when the backend sent one (a price the parser could not read, say). */
  value?: string;
}

export interface ImportPriceChange {
  old_official: string | null;
  new_official: string | null;
  old_selling: string | null;
  new_selling: string | null;
  change_pct: string | null;
  selling_rule: string;
}

export interface ImportItem {
  action: PlanAction;
  lines: number[];
  label: string;
  issues: ImportIssue[];
  medicine_id?: number;
  reason?: string;
  /** The same conflict as data: which fields disagree and the two values, so the screen can say it in either language. */
  conflict_fields?: { field: string; values: string[] }[];
  held_price?: string;
  matched_by?: string;
  opening_stock?: { units: number; lots: number };
  changes?: Record<string, [unknown, unknown]>;
  price?: ImportPriceChange;
}

export interface ImportReport {
  kind: string;
  file_sha256: string;
  file_type: string;
  rows_in_file: number;
  columns_used: string[];
  columns_ignored: string[];
  options: Record<string, unknown>;
  already_applied?: { run_id: number; applied_at: string | null; username: string } | null;
  counts: Partial<Record<PlanAction, number>>;
  warnings: number;
  stats: Record<string, number>;
  run_id: number | null;
  items: ImportItem[];
  items_total: number;
  items_truncated: boolean;
}

export interface ImportRun {
  id: number;
  kind: string;
  filename: string;
  file_sha256: string;
  rows_total: number;
  created: number;
  updated: number;
  unchanged: number;
  skipped: number;
  source_label: string;
  username: string;
  created_at: string | null;
  options?: Record<string, unknown>;
  summary?: {
    counts?: Partial<Record<PlanAction, number>>;
    stats?: Record<string, number>;
    skipped?: ImportItem[];
    skipped_total?: number;
  };
}

export interface PriceHistoryRow {
  id: number;
  field: string;
  old: number | null;
  new: number | null;
  rule: string;
  batch_id: number | null;
  run_id: number | null;
  effective_date: string | null;
  user_id: number | null;
  at: string | null;
}

/** Same list as the backend (`_CATALOG_ROLES`): the owner and the pharmacist (old inventory manager included). */
const IMPORT_ROLES = ['admin', 'pharmacist', 'inventory_manager'];
// an owner-role account passes every check that names 'admin' on the server (ROLE_ALIASES owner -> admin),
// so the screen must not refuse it the importer
export const canImportCatalog = (role?: string | null): boolean =>
  isOwnerRole(role) || (!!role && IMPORT_ROLES.includes(role));

export const MAX_FILE_BYTES = 10 * 1024 * 1024;

export type FileCheck = 'ok' | 'empty' | 'too_big' | 'old_excel' | 'bad_type';

/** Checks the file before it is sent: the server enforces the same limits, this only saves the round trip. */
export function checkImportFile(file: { name: string; size: number }): FileCheck {
  const name = file.name.toLowerCase();
  if (name.endsWith('.xls')) return 'old_excel';
  if (!(name.endsWith('.csv') || name.endsWith('.xlsx') || name.endsWith('.txt'))) return 'bad_type';
  if (file.size <= 0) return 'empty';
  if (file.size > MAX_FILE_BYTES) return 'too_big';
  return 'ok';
}

export function buildImportForm(file: File, options: ImportOptionsState, extra: Record<string, string> = {}): FormData {
  const fd = new FormData();
  fd.append('file', file);
  fd.append('overwrite', String(options.overwrite));
  fd.append('generate_missing_barcodes', String(options.generate_missing_barcodes));
  fd.append('allow_large_price_changes', String(options.allow_large_price_changes));
  fd.append('max_price_change_pct', String(clampPct(options.max_price_change_pct)));
  fd.append('add_stock_to_existing', String(options.add_stock_to_existing));
  for (const [k, v] of Object.entries(extra)) fd.append(k, v);
  return fd;
}

/** The server accepts 1..1000; an empty or silly box must not become a refused request. */
export function clampPct(v: number): number {
  const n = Math.round(Number(v));
  if (!Number.isFinite(n)) return 50;
  return Math.min(1000, Math.max(1, n));
}

export const previewImport = (kind: ImportKind, file: File, options: ImportOptionsState, signal?: AbortSignal) =>
  apiRequest<ImportReport>(`/api/catalog/import/${kind}/preview`, { method: 'POST', body: buildImportForm(file, options), signal });

export const applyImport = (kind: ImportKind, file: File, options: ImportOptionsState, expectedSha256: string, sourceLabel: string, confirmDuplicate = false) =>
  apiRequest<ImportReport>(`/api/catalog/import/${kind}/apply`, {
    method: 'POST',
    body: buildImportForm(file, options, { expected_sha256: expectedSha256, source_label: sourceLabel.trim().slice(0, 160), ...(confirmDuplicate ? { confirm_duplicate: 'true' } : {}) }),
  });

export const fetchRuns = (kind?: ImportKind, signal?: AbortSignal) =>
  apiRequest<ImportRun[]>(`/api/catalog/import/runs?limit=50${kind ? `&kind=${kind}` : ''}`, { signal });

export const fetchRun = (id: number, signal?: AbortSignal) => apiRequest<ImportRun>(`/api/catalog/import/runs/${id}`, { signal });

export const fetchPriceHistory = (medicineId: number, signal?: AbortSignal) =>
  apiRequest<PriceHistoryRow[]>(`/api/catalog/medicines/${medicineId}/price-history?limit=100`, { signal });

/** What an apply would write, from a preview: rows to create or update, and rows that stay out. */
export function writeSummary(counts: ImportReport['counts']) {
  const create = counts.create ?? 0;
  const update = counts.update ?? 0;
  const skipped = (counts.error ?? 0) + (counts.conflict ?? 0) + (counts.unmatched ?? 0) + (counts.held ?? 0);
  return { create, update, writes: create + update, skipped, unchanged: counts.unchanged ?? 0 };
}

export const normalizeKind = (kind: string): ImportKind => (kind.replace('_', '-') === 'price-list' ? 'price-list' : 'catalog');

type Pair = { en: string; ar: string };

export const ACTION_ORDER: PlanAction[] = ['error', 'conflict', 'unmatched', 'held', 'update', 'create', 'unchanged'];

export const ACTION_LABEL: Record<PlanAction, Pair> = {
  error: { en: 'Problem', ar: 'مشكلة' },
  conflict: { en: 'Conflict', ar: 'تعارض' },
  unmatched: { en: 'Not found', ar: 'غير موجود' },
  held: { en: 'Held', ar: 'معلّق' },
  update: { en: 'Update', ar: 'تحديث' },
  create: { en: 'New', ar: 'جديد' },
  unchanged: { en: 'No change', ar: 'بدون تغيير' },
};

export const ACTION_HINT: Record<PlanAction, Pair> = {
  error: { en: 'Skipped: the row has an error.', ar: 'اتخطّى: الصف فيه خطأ.' },
  conflict: { en: 'Skipped: check by hand.', ar: 'اتخطّى: راجعه بإيدك.' },
  unmatched: { en: 'Skipped: no such medicine in the catalog.', ar: 'اتخطّى: مفيش دوا بالاسم ده في الكتالوج.' },
  held: { en: 'Held: a large price move waits for your OK.', ar: 'معلّق: تغيير سعر كبير مستني موافقتك.' },
  update: { en: 'Will be updated.', ar: 'هيتحدّث.' },
  create: { en: 'Will be created.', ar: 'هيتضاف.' },
  unchanged: { en: 'Already up to date.', ar: 'متحدّث بالفعل.' },
};

/** Tone per action: problems in red/amber, writes in teal, no-ops in grey. */
export const ACTION_TONE: Record<PlanAction, string> = {
  error: 'bg-rose-100 text-rose-800',
  conflict: 'bg-rose-100 text-rose-800',
  unmatched: 'bg-amber-100 text-amber-800',
  held: 'bg-amber-100 text-amber-800',
  update: 'bg-blue-100 text-blue-800',
  create: 'bg-emerald-100 text-emerald-800',
  unchanged: 'bg-slate-100 text-slate-600',
};

export const ISSUE_LABEL: Record<string, Pair> = {
  bad_barcode: { en: 'Barcode is damaged', ar: 'الباركود تالف' },
  bad_date: { en: 'Date is not valid', ar: 'التاريخ غير صحيح' },
  bad_egs: { en: 'EGS code is not valid', ar: 'كود EGS غير صحيح' },
  bad_flag: { en: 'Yes/no value is not valid', ar: 'قيمة (نعم/لا) غير صحيحة' },
  bad_gtin: { en: 'GTIN check digit is wrong', ar: 'رقم GTIN غير صحيح' },
  bad_number: { en: 'Number is not valid', ar: 'الرقم غير صحيح' },
  bad_price: { en: 'Price is not valid', ar: 'السعر غير صحيح' },
  gtin_barcode_mismatch: { en: 'GTIN and barcode disagree', ar: 'GTIN والباركود مش متطابقين' },
  missing_name: { en: 'Name is missing', ar: 'الاسم ناقص' },
  missing_price: { en: 'Price is missing', ar: 'السعر ناقص' },
  no_identifier: { en: 'No barcode, GTIN or EGS code', ar: 'مفيش باركود ولا GTIN ولا EGS' },
  out_of_range: { en: 'Value is out of range', ar: 'القيمة خارج المدى' },
  price_rounded: { en: 'Price was rounded to 2 decimals', ar: 'السعر اتقرّب لخانتين' },
  price_too_large: { en: 'Price is too large', ar: 'السعر كبير جداً' },
  selling_above_official: { en: 'Selling price is above the official price', ar: 'سعر البيع أعلى من سعر الجمهور' },
  too_long: { en: 'Text is too long', ar: 'النص طويل جداً' },
  duplicate_in_file: { en: 'Repeated in the file, merged', ar: 'متكرر في الملف واتدمج' },
  conflict_in_file: { en: 'The rows disagree', ar: 'الصفوف مختلفة' },
  barcode_generated: { en: 'In-store barcode generated', ar: 'اتعمل باركود داخلي' },
  large_price_change: { en: 'Large price change, held', ar: 'تغيير سعر كبير، معلّق' },
  missing_barcode: { en: 'No barcode, row skipped', ar: 'مفيش باركود، الصف اتخطّى' },
  name_copied: { en: 'One name missing, the other is used', ar: 'اسم ناقص، اتستخدم الاسم التاني' },
  no_price: { en: 'No price, selling price is 0', ar: 'مفيش سعر، سعر البيع صفر' },
  missing_expiry: { en: 'Quantity without an expiry date, row skipped', ar: 'كمية من غير تاريخ صلاحية، الصف اتخطّى' },
  missing_batch: { en: 'Quantity without a batch number, row skipped', ar: 'كمية من غير رقم تشغيلة، الصف اتخطّى' },
  stock_ignored: { en: 'No quantity, expiry and batch ignored', ar: 'مفيش كمية، الصلاحية والتشغيلة اتتجاهلوا' },
  stock_not_added: { en: 'Medicine exists: quantity not added', ar: 'الدوا موجود: الكمية متضافتش' },
  stock_cost_zero: { en: 'Stock added but purchase price is 0', ar: 'المخزون اتضاف بس سعر الشراء صفر' },
  expiry_in_past: { en: 'Expiry date already passed', ar: 'تاريخ الصلاحية عدّى' },
  file_already_applied: { en: 'This exact file was already applied', ar: 'نفس الملف ده اتنفّذ قبل كده' },
  old_price_mismatch: { en: 'Old price does not match ours', ar: 'السعر القديم مش زي اللي عندنا' },
};

export const FIELD_LABEL: Record<string, Pair> = {
  name_en: { en: 'English name', ar: 'الاسم الإنجليزي' },
  name_ar: { en: 'Arabic name', ar: 'الاسم العربي' },
  brand_name: { en: 'Brand', ar: 'الماركة' },
  active_ingredient: { en: 'Active ingredient', ar: 'المادة الفعالة' },
  category: { en: 'Category', ar: 'الفئة' },
  manufacturer: { en: 'Manufacturer', ar: 'الشركة' },
  dosage_form: { en: 'Form', ar: 'الشكل' },
  strength: { en: 'Strength', ar: 'التركيز' },
  package_size: { en: 'Pack', ar: 'العبوة' },
  storage_requirements: { en: 'Storage', ar: 'التخزين' },
  gtin: { en: 'GTIN', ar: 'GTIN' },
  egs_code: { en: 'EGS code', ar: 'كود EGS' },
  barcode: { en: 'Barcode', ar: 'الباركود' },
  official_price: { en: 'Official price', ar: 'سعر الجمهور' },
  purchase_price: { en: 'Purchase price', ar: 'سعر الشراء' },
  selling_price: { en: 'Selling price', ar: 'سعر البيع' },
  min_stock: { en: 'Minimum stock', ar: 'الحد الأدنى' },
  requires_prescription: { en: 'Needs prescription', ar: 'يحتاج روشتة' },
  strips_per_box: { en: 'Strips per box', ar: 'شرائط في العلبة' },
  tablets_per_strip: { en: 'Tablets per strip', ar: 'أقراص في الشريط' },
};

export const HISTORY_FIELD_LABEL: Record<string, Pair> = {
  official_price: { en: 'Official price', ar: 'سعر الجمهور' },
  selling_price: { en: 'Selling price', ar: 'سعر البيع' },
  batch_selling_price: { en: 'Shelf batch price', ar: 'سعر تشغيلة على الرف' },
};

export const MATCHED_BY_LABEL: Record<string, Pair> = {
  gtin: { en: 'GTIN', ar: 'GTIN' },
  barcode: { en: 'barcode', ar: 'الباركود' },
  egs_code: { en: 'EGS code', ar: 'كود EGS' },
  name: { en: 'name and pack', ar: 'الاسم والعبوة' },
};

/** Look up a `{en, ar}` label; an unknown code falls back to the raw text so nothing is hidden. */
export function labelOf(table: Record<string, Pair>, key: string, lang: 'en' | 'ar'): string {
  const p = table[key];
  return p ? p[lang] : key;
}

/**
 * Why a row did not arrive, in the language the screen is in (#1729).
 *
 * The backend writes its messages in English with the spreadsheet's own column keys; the screen used to print that
 * sentence as-is under an Arabic status, so the one place the pharmacist learns what went wrong was in the other
 * language. The code and the field are already structured, so the sentence is built here from ISSUE_LABEL and
 * FIELD_LABEL, with the offending value when the backend sends it.
 */
export function issueText(iss: ImportIssue, lang: 'en' | 'ar'): string {
  const label = labelOf(ISSUE_LABEL, iss.code, lang);
  if (lang !== 'ar') return iss.message ? `${label} (${iss.message})` : label;
  const field = iss.field ? labelOf(FIELD_LABEL, iss.field, lang) : '';
  const value = iss.value;
  return [label, field ? `— ${field}` : '', value ? `: ${value}` : ''].filter(Boolean).join(' ');
}

/** A conflict row: which rows, and exactly what disagrees, named in the screen's language. */
export function conflictText(item: ImportItem, lang: 'en' | 'ar'): string {
  const rows = item.lines.join('، ');
  const fields = item.conflict_fields ?? [];
  if (!fields.length) return item.reason ?? '';
  if (lang !== 'ar') {
    const parts = fields.map((f) => `${labelOf(FIELD_LABEL, f.field, 'en')}: '${f.values[0] ?? ''}' vs '${f.values[1] ?? ''}'`);
    return `Rows ${item.lines.join(', ')} are the same product but disagree (${parts.join('; ')}).`;
  }
  const parts = fields.map((f) => `${labelOf(FIELD_LABEL, f.field, 'ar')}: «${f.values[0] ?? ''}» مقابل «${f.values[1] ?? ''}»`);
  return `الصفوف ${rows} لنفس الصنف ومختلفة في ${parts.join('، و')}.`;
}
