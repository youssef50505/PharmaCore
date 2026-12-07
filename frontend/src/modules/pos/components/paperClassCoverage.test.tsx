import React from 'react';
import { describe, expect, it } from 'vitest';
import { render } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { ReturnVoucherModal, ReturnVoucherData } from '@/modules/pos/components/ReturnVoucherModal';
import { buildThermalReceiptDocument } from '@/shared/lib/desktop';

/** Every class a paper asks for that changes its layout must exist in the thermal document.
 *
 *  The slip has its own guard (desktop.thermalCoverage.test.tsx). The voucher is the other paper the customer keeps and
 *  it is laid out by the same document, but nothing checked it: measured on the slip branch, the voucher asked for 16
 *  classes the document did not define. Colours and borders are left out on purpose - the document forces every border
 *  black and every colour black, so defining them would be work with no visible effect. What is checked is spacing and
 *  size: the gap before the signature line and the size the shop's logo prints at (#1827).
 */
const RET: ReturnVoucherData = {
  id: 12,
  return_number: 'RET-00012',
  invoice_number: 'INV-2026-0042',
  created_at: '2026-12-02T10:00:00Z',
  user_name_en: 'Dr. Omar',
  user_name_ar: 'د. عمر',
  refund_method: 'cash',
  refund_amount: 75,
  debt_part: 10,
  company_part: 5,
  reason: 'expired strips',
  items: [{ medicine_name_en: 'Panadol Extra', medicine_name_ar: 'بنادول إكسترا', unit: 'strip', quantity: 3, amount: 45 }],
};

const IDENTITY = { seller_name: 'صيدلية النور', address: 'El Geish, 12, Ismailia, Ismailia', rin: '774552901', branch_code: '0', pos_serial: 'POS-1' };

const COSMETIC = /^(bg-|border|rounded|shadow|ring-|outline-|object-|divide-|from-|to-|via-)/;
const COLOR_NAME = /^text-(slate|gray|zinc|neutral|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose|black|white)\b/;

const isCosmetic = (cls: string) => COSMETIC.test(cls) || COLOR_NAME.test(cls) || cls === 'eta-notice' || cls === 'amount';

const defined = (css: string, cls: string) => {
  const sel = '.' + cls.replace(/[[\].]/g, (m) => `\\${m}`);
  for (let i = css.indexOf(sel); i >= 0; i = css.indexOf(sel, i + 1)) {
    const next = css[i + sel.length];
    if (next && /[\s,{>:+~]/.test(next)) return true;
  }
  return false;
};

const voucherHtml = () => {
  localStorage.setItem('pharmacore_lang', 'ar');
  const { container } = render(
    <AppProvider>
      <ReturnVoucherModal
        ret={RET}
        shop={{ pharmacy_name_en: 'Al Nour', pharmacy_name_ar: 'صيدلية النور', pharmacy_logo: 'logo.png' }}
        onClose={() => {}}
        etaUuid={'a'.repeat(64)}
        etaIdentity={IDENTITY}
        etaNotice={<div className="eta-notice">E-invoice: not submitted yet.</div>}
        qrSlot={
          <div className="text-center">
            <img alt="QR" className="w-24 h-24 mx-auto rounded" src="data:image/png;base64,AAAA" />
            <div className="text-[9px] text-slate-400 mt-0.5 whitespace-nowrap">إيصال إلكتروني — ETA</div>
          </div>
        }
      />
    </AppProvider>
  );
  return container.querySelector('.print-area')!.innerHTML;
};

describe('the thermal document lays out the return voucher too', () => {
  it('defines every layout class the voucher asks for, on 80mm and on 58mm', () => {
    const used = new Set<string>();
    for (const m of voucherHtml().matchAll(/class="([^"]*)"/g)) {
      m[1].split(/\s+/).filter(Boolean).forEach((c) => used.add(c));
    }
    const layout = [...used].filter((c) => !isCosmetic(c));
    expect(layout.length).toBeGreaterThan(10); // the guard is only worth anything if it reads the real markup
    for (const paper of [80, 58] as const) {
      const css = buildThermalReceiptDocument(voucherHtml(), 'ar', paper);
      const missing = layout.filter((c) => !defined(css, c));
      expect(missing, `the ${paper}mm document does not define: ${missing.join(', ')}`).toEqual([]);
    }
  });
});
