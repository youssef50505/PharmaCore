import { localIsoDate } from '@/shared/i18n/localDate';

export interface Gs1ParseResult {
  isGs1: boolean;
  gtin: string;
  ean13: string;
  expiryDate: string | null;
  batchNumber: string;
  serialNumber: string;
  isExpired: boolean;
}

const FNC1 = '\x1d';
const AIM_PREFIX_RE = /^(?:\]d[0-9]|\]C1|\]c1)/;
// eslint-disable-next-line no-control-regex -- GS1 FNC1 (0x1d) is the separator this parser splits on
const PAREN_AI_RE = /\((\d{2,4})\)([^\x1d()]*)/g;

const FIXED_LENGTH_AIS: Record<string, number> = {
  '00': 18,
  '01': 14,
  '02': 14,
  '11': 6,
  '12': 6,
  '13': 6,
  '15': 6,
  '16': 6,
  '17': 6,
  '20': 2,
};

const VARIABLE_AIS: Record<string, number> = {
  '10': 20,
  '21': 20,
  '22': 20,
  '30': 8,
  '37': 8,
  '240': 30,
  '241': 30,
};

function parseGs1Expiry(yymmdd: string): string | null {
  if (!/^\d{6}$/.test(yymmdd)) return null;
  const yy = Number(yymmdd.slice(0, 2));
  const mm = Number(yymmdd.slice(2, 4));
  let dd = Number(yymmdd.slice(4, 6));
  if (mm < 1 || mm > 12) return null;

  const year = 2000 + yy;
  const lastDay = new Date(year, mm, 0).getDate();
  if (dd === 0) {
    dd = lastDay;
  } else if (dd < 1 || dd > lastDay) {
    return null;
  }

  return `${year}-${String(mm).padStart(2, '0')}-${String(dd).padStart(2, '0')}`;
}

function looksLikeRawGs1(body: string, hadPrefix: boolean): boolean {
  if (hadPrefix || body.includes(FNC1)) return true;
  if (/^01\d{14}/.test(body)) {
    const rest = body.slice(16);
    if (!rest) return true;
    const next2 = rest.slice(0, 2);
    if (next2 in FIXED_LENGTH_AIS || next2 in VARIABLE_AIS) return true;
  }
  return false;
}

function parseParenthesized(body: string): Record<string, string> {
  const fields: Record<string, string> = {};
  PAREN_AI_RE.lastIndex = 0;
  let match: RegExpExecArray | null;
  while ((match = PAREN_AI_RE.exec(body)) !== null) {
    const ai = match[1];
    // eslint-disable-next-line no-control-regex -- GS1 FNC1 (0x1d) is the separator this parser splits on
    const val = match[2].trim().replace(/\x1d+$/, '');
    if (!(ai in fields)) fields[ai] = val;
  }
  return fields;
}

function parseRawStream(body: string): Record<string, string> {
  const fields: Record<string, string> = {};
  let i = 0;
  const n = body.length;
  while (i < n) {
    while (i < n && body[i] === FNC1) i += 1;
    if (i >= n) break;

    const ai2 = body.slice(i, i + 2);
    const ai3 = body.slice(i, i + 3);
    if (ai2 in FIXED_LENGTH_AIS) {
      const len = FIXED_LENGTH_AIS[ai2];
      i += 2;
      const val = body.slice(i, i + len);
      i += val.length;
      // eslint-disable-next-line no-control-regex -- GS1 FNC1 (0x1d) is the separator this parser splits on
      if (!(ai2 in fields)) fields[ai2] = val.replace(/\x1d+$/, '');
    } else if (ai2 in VARIABLE_AIS) {
      const maxLen = VARIABLE_AIS[ai2];
      i += 2;
      const gsPos = body.indexOf(FNC1, i);
      const end = gsPos !== -1 ? gsPos : n;
      const val = body.slice(i, end).slice(0, maxLen);
      i = gsPos !== -1 ? gsPos + 1 : n;
      if (!(ai2 in fields)) fields[ai2] = val;
    } else if (ai3 in VARIABLE_AIS) {
      const maxLen = VARIABLE_AIS[ai3];
      i += 3;
      const gsPos = body.indexOf(FNC1, i);
      const end = gsPos !== -1 ? gsPos : n;
      const val = body.slice(i, end).slice(0, maxLen);
      i = gsPos !== -1 ? gsPos + 1 : n;
      if (!(ai3 in fields)) fields[ai3] = val;
    } else {
      const gsPos = body.indexOf(FNC1, i);
      if (gsPos === -1) break;
      i = gsPos + 1;
    }
  }
  return fields;
}

export function parseGs1Barcode(raw: string): Gs1ParseResult {
  const text = (raw || '').trim();
  if (!text) {
    return {
      isGs1: false,
      gtin: '',
      ean13: '',
      expiryDate: null,
      batchNumber: '',
      serialNumber: '',
      isExpired: false,
    };
  }

  const prefixMatch = AIM_PREFIX_RE.exec(text);
  const hadPrefix = Boolean(prefixMatch);
  let body = prefixMatch ? text.slice(prefixMatch[0].length) : text;
  while (body.startsWith(FNC1)) body = body.slice(1);

  const hasParens = /\(\d{2,4}\)/.test(body);
  let fields: Record<string, string> = {};
  let isGs1 = false;

  if (hasParens) {
    fields = parseParenthesized(body);
    isGs1 = hadPrefix || '01' in fields || '17' in fields || '10' in fields || '21' in fields;
  } else if (looksLikeRawGs1(body, hadPrefix)) {
    fields = parseRawStream(body);
    isGs1 = '01' in fields || '17' in fields || '10' in fields || '21' in fields;
  }

  if (!isGs1) {
    return {
      isGs1: false,
      gtin: '',
      ean13: text,
      expiryDate: null,
      batchNumber: '',
      serialNumber: '',
      isExpired: false,
    };
  }

  const gtinRaw = (fields['01'] || '').replace(/\s+/g, '').slice(0, 14);
  const gtin = /^\d{14}$/.test(gtinRaw) ? gtinRaw : '';
  const ean13 = gtin.length === 14 && gtin.startsWith('0') ? gtin.slice(1) : '';
  const expiryDate = parseGs1Expiry((fields['17'] || '').slice(0, 6));
  const batchNumber = (fields['10'] || '').slice(0, 20).trim();
  const serialNumber = (fields['21'] || '').slice(0, 20).trim();
  const isExpired = expiryDate !== null && expiryDate <= localIsoDate();

  return {
    isGs1: true,
    gtin,
    ean13,
    expiryDate,
    batchNumber,
    serialNumber,
    isExpired,
  };
}
