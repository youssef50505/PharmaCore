import React from 'react';
import { useApp } from '@/shared/state/AppContext';
import { digitsToAscii } from '@/shared/lib/countInput';
import type { MedicineItem } from '@/shared/types';
import type { CartLine } from '@/modules/pos/components/POSCartTable';

export interface RxCapture { prescription_no: string; patient_name: string; patient_national_id: string; prescriber_name: string; prescriber_license: string }
export const EMPTY_RX: RxCapture = { prescription_no: '', patient_name: '', patient_national_id: '', prescriber_name: '', prescriber_license: '' };

/** Controlled medicines on the cart, once each. */
export const controlledMeds = (cart: CartLine[]): MedicineItem[] => {
  const seen = new Set<number>();
  const out: MedicineItem[] = [];
  for (const l of cart) {
    if (l.medicine.controlled_class && !seen.has(l.medicine.id)) { seen.add(l.medicine.id); out.push(l.medicine); }
  }
  return out;
};

/** Typed national ID: Arabic-Indic or Persian digits become ASCII, everything that is not a digit is dropped. */
export const nationalIdInput = (raw: string): string => digitsToAscii(raw).replace(/\D/g, '');

export const rxComplete = (r?: RxCapture) =>
  !!r && !!r.prescription_no.trim() && !!r.patient_name.trim() && /^\d{14}$/.test(r.patient_national_id) && !!r.prescriber_name.trim();

/** The request field: one entry per controlled medicine in the cart, nothing for others. */
export const rxPayload = (cart: CartLine[], rx: Record<number, RxCapture>) => {
  const out: Record<number, RxCapture> = {};
  for (const m of controlledMeds(cart)) {
    const r = rx[m.id];
    if (r) out[m.id] = { prescription_no: r.prescription_no.trim(), patient_name: r.patient_name.trim(), patient_national_id: r.patient_national_id, prescriber_name: r.prescriber_name.trim(), prescriber_license: r.prescriber_license.trim() };
  }
  return out;
};

/** Prescription details for each narcotic or psychotropic line. The till will not complete the sale until every one is filled. */
export const POSControlledCapture: React.FC<{ cart: CartLine[]; rx: Record<number, RxCapture>; setRx: (v: Record<number, RxCapture>) => void }> = ({ cart, rx, setRx }) => {
  const { pick } = useApp();
  const meds = controlledMeds(cart);
  if (meds.length === 0) return null;
  const set = (id: number, patch: Partial<RxCapture>) => setRx({ ...rx, [id]: { ...(rx[id] || EMPTY_RX), ...patch } });
  const inp = 'w-full px-2 py-1 rounded-lg border border-slate-200 bg-white text-xs';
  return (
    <div className="space-y-2 p-3 rounded-xl border border-amber-300 bg-amber-50" role="group" aria-label={pick('Controlled drug prescription', 'روشتة الأدوية المخدرة')}>
      <p className="text-xs font-bold text-amber-900">{pick('Controlled drugs need the prescription details before the sale.', 'الأدوية المخدرة محتاجة بيانات الروشتة قبل البيع.')}</p>
      {meds.map((m) => {
        const r = rx[m.id] || EMPTY_RX;
        const idBad = r.patient_national_id !== '' && !/^\d{14}$/.test(r.patient_national_id);
        const name = pick(m.name_en, m.name_ar);
        return (
          <fieldset key={m.id} data-rx-med={m.id} className="grid grid-cols-2 gap-1.5">
            <legend className="text-xs font-bold text-slate-800 mb-1">{name}{rxComplete(r) ? '' : ` (${pick('incomplete', 'ناقص')})`}</legend>
            <input aria-label={`${name}: ${pick('Prescription number', 'رقم الروشتة')}`} placeholder={pick('Prescription no.', 'رقم الروشتة')} maxLength={60} value={r.prescription_no} onChange={(e) => set(m.id, { prescription_no: e.target.value })} className={inp} />
            <input aria-label={`${name}: ${pick('Patient name', 'اسم المريض')}`} placeholder={pick('Patient name', 'اسم المريض')} maxLength={140} value={r.patient_name} onChange={(e) => set(m.id, { patient_name: e.target.value })} className={inp} />
            <input aria-label={`${name}: ${pick('Patient national ID', 'الرقم القومي للمريض')}`} aria-invalid={idBad} inputMode="numeric" placeholder={pick('National ID (14 digits)', 'الرقم القومي (14 رقم)')} maxLength={14} value={r.patient_national_id} onChange={(e) => set(m.id, { patient_national_id: nationalIdInput(e.target.value) })} className={`${inp} ${idBad ? 'border-rose-400' : ''}`} />
            <input aria-label={`${name}: ${pick('Prescriber name', 'اسم الطبيب')}`} placeholder={pick('Prescriber name', 'اسم الطبيب')} maxLength={140} value={r.prescriber_name} onChange={(e) => set(m.id, { prescriber_name: e.target.value })} className={inp} />
            <input aria-label={`${name}: ${pick('Prescriber license (optional)', 'رقم ترخيص الطبيب (اختياري)')}`} placeholder={pick('License no. (optional)', 'رقم الترخيص (اختياري)')} maxLength={60} value={r.prescriber_license} onChange={(e) => set(m.id, { prescriber_license: e.target.value })} className={`${inp} col-span-2`} />
            {idBad && <p role="alert" className="col-span-2 text-xs text-rose-700">{pick('The national ID must be exactly 14 digits.', 'الرقم القومي لازم يكون 14 رقم بالظبط.')}</p>}
          </fieldset>
        );
      })}
    </div>
  );
};
