import React, { useEffect, useRef, useState } from 'react';
import { buildLabelSheetDocument, loadLabelSheetOptions, nameFitsInCell, printDocument, saveLabelSheetOptions, sheetIsReadable, LABEL_PRESETS, LabelSheetOptions } from '@/modules/catalog/lib/labelSheet';
import JsBarcode from 'jsbarcode/src/JsBarcode.js';
import { qrToDataURL } from '@/shared/lib/qrCode';
import { ScanBarcode, Printer, ShoppingCart, Search } from 'lucide-react';
import { apiRequest } from '@/shared/api/api';
import { formatDate, formatNum } from '@/shared/i18n/i18n';
import { parseGs1Barcode } from '@/shared/lib/gs1Parser';
import { hasValidGs1CheckDigit } from '@/shared/lib/barcodeCheck';
import { digitsToAscii, parseCount } from '@/shared/lib/countInput';
import { useApp } from '@/shared/state/AppContext';
import { MedicineItem } from '@/shared/types';

const ARABIC_INDIC = '٠١٢٣٤٥٦٧٨٩';
const EXT_ARABIC_INDIC = '۰۱۲۳۴۵۶۷۸۹';
const toWesternDigits = (value: string) =>
  (value || '').replace(/[٠-٩۰-۹]/g, (ch) => {
    const i = ARABIC_INDIC.indexOf(ch);
    return String(i >= 0 ? i : EXT_ARABIC_INDIC.indexOf(ch));
  });

export const BarcodeStudioPage: React.FC = () => {
  const { lang, pick, money, notify, setPage, setPosQuickBarcode } = useApp();
  const [pickerQuery, setPickerQuery] = useState('');
  const [pickerResults, setPickerResults] = useState<MedicineItem[]>([]);
  const [searchedTerm, setSearchedTerm] = useState('');
  const [scanInput, setScanInput] = useState('');
  const [selected, setSelected] = useState<MedicineItem | null>(null);
  const [copiesRaw, setCopiesRaw] = useState('6');
  // Typed with any keyboard: parseCount understands Arabic-Indic digits; an empty or invalid field keeps the sheet at one label.
  const copiesParsed = parseCount(copiesRaw);
  const labelCopies = 'value' in copiesParsed ? Math.max(1, Math.min(24, copiesParsed.value)) : 1;
  // The sticker stock, not the window: the sheet prints at these millimetres (#2234). Kept per device because it
  // describes the roll or the A4 sheet loaded in this printer.
  const [sheet, setSheet] = useState<LabelSheetOptions | null>(() => loadLabelSheetOptions(lang));
  useEffect(() => { setSheet((prev) => (prev ? { ...prev, lang } : prev)); }, [lang]);
  const updateSheet = (patch: Partial<LabelSheetOptions>) => {
    setSheet((prev) => {
      const next = { ...(prev ?? LABEL_PRESETS.a4_3x8), ...patch, lang };
      saveLabelSheetOptions(next);
      return next;
    });
  };
  const printLabels = () => {
    if (!selected) return;
    if (!sheet) {
      // No stock chosen: the sheet is not guessed, because a guessed sheet is a sheet of misaligned stickers.
      notify(lang === 'ar' ? 'اختار نوع ورق الملصقات الأول' : 'Choose the label sheet first', 'error');
      return;
    }
    if (!sheetIsReadable(sheet)) {
      // A cell this narrow prints bars a scanner cannot resolve: refuse by name instead of printing a broken label.
      notify(lang === 'ar'
        ? 'الخلية صغيرة على باركود مقروء — كبّر عرض الملصق أو قلّل عدد الأعمدة'
        : 'The cell is too small for a readable barcode - widen the label or use fewer columns', 'error');
      return;
    }
    const expiry = selected.nearest_expiry ? formatDate(selected.nearest_expiry, lang) : null;
    const labels = Array.from({ length: labelCopies }).map(() => ({
      name: pick(selected.name_en, selected.name_ar),
      barcodeSvg: barcodeImg,
      barcodeText: selected.barcode,
      price: money(selected.selling_price),
      expiry,
    }));
    if (labels.some((l) => !nameFitsInCell(l.name, sheet))) {
      // A cut name hides the dose or the pack size: refuse the sheet instead of printing a label that lies.
      notify(lang === 'ar'
        ? 'الاسم طويل على الملصق ده — غيّر المقاس أو اطبع ملصق تاني'
        : 'The name is too long for this label - change the size or print another label', 'error');
      return;
    }
    printDocument(buildLabelSheetDocument(labels, sheet));
  };
  const [qrDataUrl, setQrDataUrl] = useState('');
  const [barcodeError, setBarcodeError] = useState(false);
  // The drawn CODE-128 as an image source, so every printed label carries a scannable bar pattern, not only the digits.
  const [barcodeImg, setBarcodeImg] = useState('');
  const barcodeSvgRef = useRef<SVGSVGElement>(null);

  // The picker searches the server (debounced, bounded page) instead of preloading the whole
  // catalogue: a 1200-medicine pharmacy used to pay 3 paged requests and 1200 <option> nodes on mount.
  useEffect(() => {
    const term = pickerQuery.trim();
    if (!term) {
      setPickerResults([]);
      setSearchedTerm('');
      return;
    }
    const ctl = new AbortController();
    const timer = setTimeout(() => {
      const qs = new URLSearchParams({ search: term, limit: '20' });
      apiRequest<MedicineItem[]>(`/api/medicines?${qs.toString()}`, { signal: ctl.signal })
        .then((list) => { setPickerResults(Array.isArray(list) ? list : []); setSearchedTerm(term); })
        .catch((e: any) => { if (e?.name !== 'AbortError') notify(e?.message || (lang === 'ar' ? 'تعذر البحث عن الأدوية' : 'Could not search medicines'), 'error'); });
    }, 300);
    return () => { clearTimeout(timer); ctl.abort(); };
  }, [pickerQuery]);

  useEffect(() => {
    if (!selected) return;
    if (barcodeSvgRef.current) {
      try {
        // CODE-128 encodes ASCII only: a code saved with Arabic-Indic digits is drawn in Western digits.
        JsBarcode(barcodeSvgRef.current, toWesternDigits(selected.barcode), {
          format: 'CODE128',
          width: 1.5,
          height: 52,
          displayValue: true,
          fontSize: 12,
          margin: 4,
        });
        setBarcodeError(false);
        setBarcodeImg(`data:image/svg+xml,${encodeURIComponent(barcodeSvgRef.current.outerHTML)}`);
      } catch {
        setBarcodeError(true);
        setBarcodeImg('');
        // invalid barcode format: clear the old drawing so the previous medicine's barcode is not shown for this one
        barcodeSvgRef.current.replaceChildren();
      }
    }
    const payload = JSON.stringify({
      id: selected.id,
      barcode: selected.barcode,
      name: selected.name_en,
      price_egp: selected.selling_price,
      batch: selected.nearest_batch_number,
      exp: selected.nearest_expiry,
    });
    qrToDataURL(payload, { width: 150, margin: 1 }).then(setQrDataUrl).catch(() => setQrDataUrl(''));
  }, [selected]);

  const handleLookup = async (e: React.FormEvent) => {
    e.preventDefault();
    const code = digitsToAscii(scanInput.trim());
    if (!code) return;
    try {
      // A 2D pack scan is a GS1 string; the catalogue is keyed by the plain GTIN/EAN-13.
      // `code` is ascii-folded first, so Arabic-Indic digits work for GS1 and plain barcodes alike.
      const g = parseGs1Barcode(code);
      const candidates = Array.from(new Set([g.ean13, g.gtin, code].filter(Boolean)));
      let med: MedicineItem | null = null;
      let lastErr: unknown = null;
      for (const code of candidates) {
        try {
          med = await apiRequest<MedicineItem>(`/api/medicines/barcode/${encodeURIComponent(code)}`);
          break;
        } catch (e) {
          lastErr = e;
        }
      }
      if (!med) throw lastErr;
      setSelected(med);
      notify(lang === 'ar' ? `تم العثور على: ${pick(med.name_en, med.name_ar)}` : `Matched: ${med.name_en}`);
    } catch (err: any) {
      notify(err.message, 'error');
    }
  };

  return (
    <div className="space-y-6">
      {/* Scanner Lookup Bar */}
      <form onSubmit={handleLookup} className="bg-white rounded-2xl border border-slate-200 p-4 flex flex-wrap gap-3 items-center">
        <div className="relative flex-1 min-w-[240px]">
          <ScanBarcode className="w-5 h-5 text-teal-700 absolute start-3.5 top-1/2 -translate-y-1/2" />
          <input aria-label={lang === 'ar' ? 'امسح أو اكتب الباركود (مثال: 6221001000014) واضغط Enter...' : 'Scan or enter barcode (e.g. 6221001000014) and press Enter...'}
            value={scanInput}
            onChange={(e) => setScanInput(e.target.value)}
            placeholder={lang === 'ar' ? 'امسح أو اكتب الباركود (مثال: 6221001000014) واضغط Enter...' : 'Scan or enter barcode (e.g. 6221001000014) and press Enter...'}
            aria-label={lang === 'ar' ? 'باركود الدواء' : 'Medicine barcode'}
            className="w-full ps-11 pe-4 py-2.5 rounded-xl border border-slate-200 font-mono text-sm outline-none focus:border-teal-600"
          />
        </div>
        <button type="submit" className="px-4 py-2.5 rounded-xl bg-teal-700 text-white text-xs font-bold inline-flex items-center gap-1.5 cursor-pointer">
          <Search className="w-4 h-4" />
          {lang === 'ar' ? 'بحث بالباركود' : 'Lookup Barcode'}
        </button>
        <div className="relative flex-1 min-w-[240px]">
          <Search className="w-4 h-4 text-slate-400 absolute start-3.5 top-1/2 -translate-y-1/2" />
          <input aria-label={lang === 'ar' ? 'ابحث بالاسم أو الكود لاختيار دواء...' : 'Search by name or code to pick a medicine...'}
            value={pickerQuery}
            onChange={(e) => setPickerQuery(e.target.value)}
            placeholder={lang === 'ar' ? 'ابحث بالاسم أو الكود لاختيار دواء...' : 'Search by name or code to pick a medicine...'}
            className="w-full ps-10 pe-4 py-2.5 rounded-xl border border-slate-200 text-xs font-semibold outline-none focus:border-teal-600"
          />
          {(pickerResults.length > 0 || (searchedTerm && searchedTerm === pickerQuery.trim())) && (
            <ul className="absolute z-20 inset-x-0 top-full mt-1 max-h-64 overflow-auto rounded-xl border border-slate-200 bg-white shadow-lg divide-y divide-slate-100">
              {pickerResults.map((m) => (
                <li key={m.id}>
                  <button
                    type="button"
                    onClick={() => { setSelected(m); setPickerQuery(''); setPickerResults([]); setSearchedTerm(''); }}
                    className="w-full text-start px-3 py-2 text-xs font-semibold hover:bg-teal-50 cursor-pointer"
                  >
                    {pick(m.name_en, m.name_ar)} (<span dir="ltr" className="font-mono">{m.barcode}</span>)
                  </button>
                </li>
              ))}
              {pickerResults.length === 0 && (
                <li role="status" className="px-3 py-2 text-xs text-slate-500">
                  {lang === 'ar'
                    ? 'لا توجد نتائج مطابقة. يمكنك إضافة الدواء من صفحة الأدوية.'
                    : 'No matching medicines. You can add the medicine on the Medicines page.'}
                </li>
              )}
            </ul>
          )}
        </div>
      </form>

      {!selected && (
        <div className="bg-white rounded-2xl border border-dashed border-slate-300 p-8 text-center text-sm text-slate-500">
          {lang === 'ar'
            ? 'امسح باركود أو ابحث عن دواء بالاسم لعرض الباركود وتجهيز الملصقات.'
            : 'Scan a barcode or search for a medicine by name to preview its barcode and prepare labels.'}
        </div>
      )}

      {selected && (
        <div className="grid grid-cols-1 xl:grid-cols-2 gap-6">
          {/* Live Barcode + QR Card */}
          <div className="bg-white rounded-2xl border border-slate-200 p-5 sm:p-6 space-y-5 min-w-0">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="min-w-0">
                <h3 className="text-lg font-extrabold text-slate-900">{pick(selected.name_en, selected.name_ar)}</h3>
                <p className="text-xs text-slate-500" data-testid="medicine-subtitle">
                  {[selected.active_ingredient, selected.strength, selected.dosage_form].filter(Boolean).map((part, i) => (
                    <React.Fragment key={i}>
                      {i > 0 && ' • '}
                      <bdi>{part}</bdi>
                    </React.Fragment>
                  ))}
                </p>
              </div>
              <button
                onClick={() => {
                  setPosQuickBarcode(selected.barcode);
                  setPage('pos');
                }}
                className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl bg-teal-700 text-white text-xs font-bold cursor-pointer whitespace-nowrap shrink-0"
              >
                <ShoppingCart className="w-4 h-4" />
                {lang === 'ar' ? 'إضافة للكاشير' : 'Send to POS'}
              </button>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 items-center p-4 rounded-2xl bg-slate-50 border border-slate-200">
              <div className="flex flex-col items-center bg-white p-3 rounded-xl border border-slate-200 min-w-0 overflow-hidden">
                <div className="text-[11px] font-bold text-slate-500 mb-1">{lang === 'ar' ? 'باركود CODE-128' : 'CODE-128 BARCODE'}</div>
                <svg ref={barcodeSvgRef} className="max-w-full h-auto" />
                {barcodeError && (
                  <p role="alert" className="text-[11px] font-semibold text-rose-600 text-center">
                    {lang === 'ar'
                      ? 'تعذر رسم الباركود: الكود فيه رموز غير مدعومة (CODE-128 يقبل أرقامًا وحروفًا إنجليزية فقط). صحّح الباركود من شاشة الأدوية.'
                      : 'Could not draw the barcode: the code has characters CODE-128 cannot encode. Fix the barcode in Medicines.'}
                  </p>
                )}
                {hasValidGs1CheckDigit(selected.barcode) === false && (
                  <p role="alert" className="text-xs font-bold text-amber-700 text-center">
                    {lang === 'ar' ? 'رقم التحقق (آخر خانة) في هذا الباركود غير صحيح. راجع الكود قبل الطباعة.' : 'The check digit (last digit) of this barcode is wrong. Verify the code before printing labels.'}
                  </p>
                )}
              </div>
              <div className="flex flex-col items-center bg-white p-3 rounded-xl border border-slate-200 min-w-0 overflow-hidden">
                <div className="text-[11px] font-bold text-slate-500 mb-1">{lang === 'ar' ? 'رمز QR الداخلي' : 'INTERNAL QR CODE'}</div>
                {qrDataUrl && <img src={qrDataUrl} alt={pick('Medicine QR', 'QR الدواء')} className="w-28 h-28 sm:w-32 sm:h-32 max-w-full h-auto" />}
              </div>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 text-center text-xs">
              <div className="p-3 rounded-xl bg-slate-50">
                <div className="text-slate-400">{lang === 'ar' ? 'السعر' : 'Price'}</div>
                <div className="font-extrabold text-teal-700 mt-0.5 tabular-nums">{money(selected.selling_price)}</div>
              </div>
              <div className="p-3 rounded-xl bg-slate-50">
                <div className="text-slate-400">{lang === 'ar' ? 'المتاح' : 'Available'}</div>
                <div className="font-extrabold text-slate-900 mt-0.5 tabular-nums">{formatNum(selected.available_quantity, lang)}</div>
              </div>
              <div className="p-3 rounded-xl bg-slate-50">
                <div className="text-slate-400">{lang === 'ar' ? 'أقرب صلاحية (FEFO)' : 'FEFO Expiry'}</div>
                <div className="font-extrabold text-slate-900 mt-0.5 tabular-nums">{formatDate(selected.nearest_expiry, lang)}</div>
              </div>
            </div>
          </div>

          {/* Printable Sticker Sheet */}
          <div className="bg-white rounded-2xl border border-slate-200 p-5 sm:p-6 space-y-4 min-w-0">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="font-bold text-slate-900">{lang === 'ar' ? 'طباعة ملصقات الباركود' : 'Printable Barcode Label Sheet'}</h3>
              <div className="flex items-center gap-2 shrink-0">
                <select
                  aria-label={lang === 'ar' ? 'نوع ورق الملصقات' : 'Label sheet'}
                  value={sheet?.page === 'roll' ? 'roll' : sheet ? 'a4' : ''}
                  onChange={(e) => updateSheet(e.target.value === 'roll' ? LABEL_PRESETS.roll_50x30 : LABEL_PRESETS.a4_3x8)}
                  className="px-2 py-1.5 rounded-lg border border-slate-200 text-xs bg-white"
                >
                  <option value="">{lang === 'ar' ? 'اختار الورق…' : 'Choose sheet…'}</option>
                  <option value="a4">{lang === 'ar' ? 'فرخ A4' : 'A4 sheet'}</option>
                  <option value="roll">{lang === 'ar' ? 'رول ٥٠×٣٠' : 'Roll 50x30'}</option>
                </select>
                {(['cellWidthMm', 'cellHeightMm', 'columns', 'marginMm'] as const).map((key) => (
                  <input
                    key={key}
                    aria-label={{ cellWidthMm: 'عرض الملصق (مم)', cellHeightMm: 'ارتفاع الملصق (مم)', columns: 'عدد الأعمدة', marginMm: 'هامش الصفحة (مم)' }[key]}
                    type="text"
                    inputMode="numeric"
                    value={sheet ? String(sheet[key]) : ''}
                    onChange={(e) => {
                      const n = Number(e.target.value.replace(/[^0-9.]/g, ''));
                      if (!Number.isFinite(n) || n < 0) return;
                      updateSheet({ [key]: key === 'columns' ? Math.max(1, Math.min(8, Math.round(n))) : Math.min(210, n) } as Partial<LabelSheetOptions>);
                    }}
                    className="w-14 px-2 py-1.5 rounded-lg border border-slate-200 text-xs text-center"
                  />
                ))}
                <input
                  aria-label={lang === 'ar' ? 'عدد الملصقات' : 'Label copies'}
                  type="text"
                  inputMode="numeric"
                  value={copiesRaw}
                  onChange={(e) => setCopiesRaw(e.target.value)}
                  className="w-16 px-2 py-1.5 rounded-lg border border-slate-200 text-xs text-center"
                />
                <span className="text-[11px] font-bold text-slate-500 whitespace-nowrap">
                  {sheet
                    ? `${sheet.cellWidthMm}×${sheet.cellHeightMm} مم · ${sheet.columns} ${lang === 'ar' ? 'أعمدة' : 'cols'}`
                    : (lang === 'ar' ? 'مفيش ورق متحدد' : 'No sheet chosen')}
                </span>
                <button
                  onClick={printLabels}
                  className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-slate-900 text-white text-xs font-bold cursor-pointer whitespace-nowrap"
                >
                  <Printer className="w-4 h-4" />
                  {lang === 'ar' ? 'طباعة الملصقات' : 'Print Labels'}
                </button>
              </div>
            </div>

            <div className="print-area grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2.5 p-3 rounded-2xl border border-dashed border-slate-300 bg-slate-50/50">
              {Array.from({ length: labelCopies }).map((_, i) => (
                <div key={i} className="bg-white p-2.5 rounded-xl border border-slate-300 text-center space-y-1 min-w-0 overflow-hidden">
                  <div className="text-[11px] font-bold text-slate-900 truncate">{pick(selected.name_en, selected.name_ar)}</div>
                  {barcodeImg ? (
                    <img src={barcodeImg} alt={selected.barcode} className="mx-auto max-w-full h-10 object-contain" />
                  ) : (
                    <div className="font-mono text-[10px] tracking-normal bg-slate-900 text-white py-1 px-1.5 rounded truncate" dir="ltr">
                      {selected.barcode}
                    </div>
                  )}
                  <div className="flex flex-wrap justify-between gap-x-2 gap-y-0.5 text-[10px] font-bold text-slate-700 pt-0.5">
                    <span className="whitespace-nowrap">{money(selected.selling_price)}</span>
                    <span className="whitespace-nowrap">{lang === 'ar' ? 'الصلاحية' : 'Exp'}: {selected.nearest_expiry ? formatDate(selected.nearest_expiry, lang) : '-'}</span>
                  </div>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
