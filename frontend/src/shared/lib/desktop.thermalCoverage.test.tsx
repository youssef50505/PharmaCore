import React from 'react';
import { describe, expect, it } from 'vitest';
import { render } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { POSReceiptModal } from '@/modules/pos/components/POSReceiptModal';
import { buildThermalReceiptDocument } from '@/shared/lib/desktop';
import { SaleRecord } from '@/shared/types';

/** The desktop shell does not print the slip with the app's stylesheet: it wraps the slip's HTML in a document with its
 *  own class list. A class the slip uses and that document does not define prints unstyled on the roll - that is how the
 *  UUID and the QR ran off an 80mm paper (#1826). So the document must cover every size and layout class the slip
 *  actually emits, and this derives that list from the markup instead of naming it by hand. */
const SALE: SaleRecord = {
  id: 604, invoice_number: 'INV-2026-0105', branch_id: 1, branch_name_en: 'Main', branch_name_ar: 'الرئيسي',
  customer_id: null, cashier_id: 1, cashier_name_en: 'Owner', cashier_name_ar: 'المدير',
  subtotal: 8.7, discount_amount: 0, tax_amount: 1.07, total_amount: 9.77, total_cost: 6, profit: 3.77,
  amount_paid: 9.77, change_amount: 0, payment_method: 'cash', status: 'completed',
  loyalty_points_earned: 0, loyalty_points_redeemed: 0, notes: '', created_at: '2026-12-07T05:10:00Z',
  items: [{ id: 1, medicine_id: 10, medicine_name_en: 'Panadol', medicine_name_ar: 'بنادول', batch_number: 'B1',
            quantity: 1, unit_price: 8.7, unit_cost: 6, discount_amount: 0, line_total: 8.7 }],
};

const IDENTITY = { seller_name: 'صيدلية النور', address: 'El Geish, 12, Ismailia, Ismailia', rin: '774552901', branch_code: '0', pos_serial: 'POS-1' };

const renderSlip = () => {
  localStorage.setItem('pharmacore_lang', 'ar');
  const { container } = render(
    <AppProvider>
      <POSReceiptModal
        sale={SALE}
        shop={{ pharmacy_name_en: 'Al Nour', pharmacy_name_ar: 'صيدلية النور' }}
        onClose={() => {}}
        etaUuid={'a'.repeat(64)}
        etaIdentity={IDENTITY}
        etaNotice={<div className="border border-red-700">E-invoice: not submitted yet.</div>}
        qrSlot={<img alt="QR" src="data:image/png;base64,AAAA" className="w-24 h-24 mx-auto rounded" />}
      />
    </AppProvider>
  );
  return container;
};

const slipHtml = () => renderSlip().querySelector('.print-area')!.innerHTML;

const cssOf = (paper: 80 | 58) => buildThermalReceiptDocument(slipHtml(), 'ar', paper);

const classesIn = (html: string) => {
  const out = new Set<string>();
  for (const m of html.matchAll(/class="([^"]*)"/g)) m[1].split(/\s+/).filter(Boolean).forEach((c) => out.add(c));
  return out;
};

const selectorFor = (cls: string) => '.' + cls.replace(/[[\].]/g, (m) => `\\${m}`);

describe('the thermal document covers what the slip emits', () => {
  it('defines every arbitrary text size the slip asks for, on 80mm and on 58mm', () => {
    const sizes = [...classesIn(slipHtml())].filter((c) => /^text-\[[\d.]+px\]$/.test(c));
    expect(sizes.length).toBeGreaterThan(0);
    for (const paper of [80, 58] as const) {
      const css = cssOf(paper);
      for (const size of sizes) {
        expect(css, `${size} is used by the slip but not defined for ${paper}mm`).toContain(selectorFor(size));
      }
    }
  });

  it('defines the layout classes the e-invoice block depends on', () => {
    const used = classesIn(slipHtml());
    // the block that broke: a column, a token that has to break, a caption that must not wrap
    expect(used.has('flex-col')).toBe(true);
    expect(used.has('break-all')).toBe(true);
    for (const paper of [80, 58] as const) {
      const css = cssOf(paper);
      for (const cls of ['flex-col', 'break-all', 'whitespace-nowrap', 'leading-tight', 'leading-snug', 'gap-1', 'mx-auto']) {
        expect(css, `${cls} is missing from the ${paper}mm document`).toContain(selectorFor(cls));
      }
    }
  });

  it('keeps the paper inside the printable width on both rolls', () => {
    expect(cssOf(80)).toContain('width: 76mm');
    expect(cssOf(58)).toContain('width: 54mm');
  });
});

const ruleOf = (css: string, selector: string) => {
  const at = css.indexOf(selector + ' {');
  if (at < 0) return '';
  return css.slice(at, css.indexOf('}', at));
};

describe('the paper keeps clear of the head and the QR keeps its size', () => {
  it('leaves a margin for the thermal head on both sides of the roll', () => {
    for (const paper of [80, 58] as const) {
      const css = cssOf(paper);
      // the receipt box is narrower than the roll and centred on it, so the 2-4mm the head cannot print on each side
      // falls outside the content (#1826 printed the UUID line flush against the edge)
      expect(ruleOf(css, 'html, body'), `html, body is not the full ${paper}mm roll`).toContain(`width: ${paper}mm`);
      const receipt = ruleOf(css, '.thermal-receipt');
      expect(receipt, 'the receipt box is not centred on the roll').toContain('margin: 0 auto');
      const side = /padding:\s*[\d.]+mm\s+([\d.]+)mm/.exec(receipt);
      expect(side, 'the receipt box has no horizontal padding').not.toBeNull();
      expect(Number(side![1])).toBeGreaterThanOrEqual(3);
    }
  });

  it('draws the QR at the 24mm the slip asks for instead of the logo cap', () => {
    for (const paper of [80, 58] as const) {
      const css = cssOf(paper);
      // a generic img cap of 18mm tall would letterbox the 24mm QR and shrink it under the size that scans reliably
      expect(ruleOf(css, '.w-24')).toContain('max-width: 24mm');
      expect(ruleOf(css, '.h-24')).toContain('max-height: 24mm');
    }
  });
});

describe('Arabic is never set in a monospace family', () => {
  const MONO = ['monospace', 'courier', 'courier new', 'consolas', 'monaco', 'menlo', 'dejavu sans mono', 'mono'];
  const ARABIC = /[\u0600-\u06FF]/;

  it('the document\'s own font stack does not fall back to a monospace family for Arabic', () => {
    for (const paper of [80, 58] as const) {
      const rule = ruleOf(cssOf(paper), 'html, body');
      const stack = /font-family:\s*([^;]+);/.exec(rule);
      expect(stack, 'the document sets no font stack').not.toBeNull();
      const families = stack![1].split(',').map((f) => f.trim().replace(/^['"]|['"]$/g, '').toLowerCase());
      // the first family that can actually be there on the shop's printer decides; a monospace one renders every
      // Arabic letter at a fixed advance, which is what printed «ص يدل ية» instead of «صيدلية» (#1826)
      const firstMono = families.findIndex((f) => MONO.includes(f));
      expect(firstMono, `the ${paper}mm document reaches for ${families[firstMono]} before any Arabic-capable family`)
        .toBe(-1);
    }
  });

  it('keeps font-mono for Latin and figures only', () => {
    const container = renderSlip();
    const mono = [...container.querySelectorAll('.font-mono')];
    expect(mono.length).toBeGreaterThan(0); // the UUID and the invoice number are Latin and stay monospace
    const arabicOnMono = mono.filter((el) => ARABIC.test(el.textContent || '')).map((el) => (el.textContent || '').trim());
    expect(arabicOnMono).toEqual([]);
  });
});
