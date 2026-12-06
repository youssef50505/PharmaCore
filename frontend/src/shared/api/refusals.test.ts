import { beforeEach, describe, expect, it, vi } from 'vitest';
import { apiRequest } from '@/shared/api/api';
import { INVENTORY_ERRORS } from './inventoryErrors';
import { POS_ERRORS, refusalText } from './refusals';

// these tests assert the Arabic client sentences: the shared test setup pins English
beforeEach(() => localStorage.setItem('pharmacore_lang', 'ar'));

const say = (ar: string, en: string) => (localStorage.getItem('pharmacore_lang') === 'en' ? en : ar);
const ARABIC = /[\u0600-\u06FF]/;
const LATIN = /[A-Za-z]/;
const RAW_STATUS = /\b(held|resumed|discarded|active|inactive|pending|completed)\b/i;

describe('a refusal is resolved per code and per screen', () => {
  // [code, screen, what the server said, the sentence the person must read]
  const table: [string, 'pos' | 'inventory' | 'delivery' | undefined, string, string][] = [
    ['medicine_not_found', 'pos', 'Medicine #13 not found or no longer sold', POS_ERRORS.medicine_not_found[0]],
    ['medicine_not_found', 'inventory', 'Medicine #13 not found', INVENTORY_ERRORS.medicine_not_found[0]],
    // a screen that names no scope keeps the chain it has always had, so nothing else changes wording
    ['medicine_not_found', undefined, 'Medicine #13 not found', INVENTORY_ERRORS.medicine_not_found[0]],
    ['stock_insufficient', 'inventory', 'batch has 3', INVENTORY_ERRORS.stock_insufficient[0]],
    ['held_invoice_decided', 'pos', 'This held invoice was already decided by another till.', POS_ERRORS.held_invoice_decided[0]],
  ];

  for (const [code, scope, detail, expected] of table) {
    it(`${code} on ${scope ?? 'no screen'} says the sentence for that screen`, () => {
      expect(refusalText(code, scope, say, detail)).toBe(expected);
    });
  }

  it('the till keeps its own sentence even when the server sent one in Arabic', () => {
    // the medicine is stopped, not an unknown barcode: the till's fact wins on the till (#1471)
    const serverSays = 'الدواء ده متوقف. شغّله الأول.';
    expect(refusalText('medicine_not_found', 'pos', say, serverSays)).toBe(POS_ERRORS.medicine_not_found[0]);
  });

  it('a sentence the server built for this refusal wins on the till, because it carries the count', () => {
    // the sale is short across every batch and unit; the server names the medicine and the sellable count,
    // and no fixed sentence can (#1493)
    const serverSays = 'أنتينال 200 مجم: المتاح للبيع 3 وحدة بس (علب وشرايط وأقراص مع بعض). قلّل الكمية أو اعمل تحديث لقائمة الأدوية.';
    expect(refusalText('stock_insufficient', 'pos', say, serverSays)).toBe(serverSays);
  });

  it('an English server sentence never reaches the counter', () => {
    const english = 'Antinal: only 3 tablets in stock for this invoice (boxes + strips + tablets together).';
    expect(refusalText('stock_insufficient', 'pos', say, english)).toBe(INVENTORY_ERRORS.stock_insufficient[0]);
  });

  it('says nothing when no map and no scope cover the code', () => {
    expect(refusalText('', 'pos', say, '')).toBeNull();
  });
});

describe('the till sentences a cashier reads', () => {
  it('are Arabic, with no Latin words and no raw status value', () => {
    for (const [code, [ar]] of Object.entries(POS_ERRORS)) {
      expect(ARABIC.test(ar), `${code} has no Arabic`).toBe(true);
      expect(LATIN.test(ar), `${code} carries Latin words: ${ar}`).toBe(false);
      expect(RAW_STATUS.test(ar), `${code} shows a raw status: ${ar}`).toBe(false);
    }
  });

  it('tell the cashier what happened and what to do next', () => {
    // the action is the point of the sentence: re-scanning a stopped medicine or lowering a quantity on a
    // sale that is fine after a refresh both leave the counter stuck
    expect(POS_ERRORS.medicine_not_found[0]).toContain('شيل السطر');
    expect(POS_ERRORS.held_invoice_decided[0]).toContain('تحديث');
  });
});

describe('the scope reaches the resolver through apiRequest', () => {
  it('throws the till sentence for a sale refused as medicine_not_found', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ detail: 'Medicine #13 not found or no longer sold', code: 'medicine_not_found' }), {
        status: 404,
        headers: { 'content-type': 'application/json' },
      }),
    ));

    await expect(
      apiRequest('/api/sales', { method: 'POST', body: '{}', refusalScope: 'pos' }),
    ).rejects.toThrow(POS_ERRORS.medicine_not_found[0]);
  });

  it('throws the inventory sentence for the same code when the caller names no screen', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ detail: 'Medicine #13 not found', code: 'medicine_not_found' }), {
        status: 404,
        headers: { 'content-type': 'application/json' },
      }),
    ));

    await expect(apiRequest('/api/medicines/13')).rejects.toThrow(INVENTORY_ERRORS.medicine_not_found[0]);
  });
});
