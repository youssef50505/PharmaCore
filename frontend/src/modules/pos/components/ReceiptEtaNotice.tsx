/**
 * The e-invoice notice on the printed slip (#1780).
 *
 * The till prints the HTML slip, not the A4 PDF, so the paper the customer and the tax inspector actually hold is
 * this one. It has to say what the system is doing: sending switched off, settings incomplete, submission failed,
 * still in the queue, or nothing submitted. A slip that carries a QR it cannot stand behind is worse than a slip
 * that says the invoice was not submitted.
 *
 * Three states, told apart in shape and in words, and sized for 80mm: the box replaces the QR, never sits beside it.
 */
import type { ReactNode } from 'react';

export type ReceiptEta = {
  /** ok | disabled | missing | pending, from /api/einvoice/sales/{id}/payload */
  state: string;
  /** which settings are missing, in the names the settings screen uses */
  detail?: string;
  /** the sale's own eta_status: pending_config | queued | submitted | valid | failed */
  etaStatus?: string;
};

export type EtaNoticeText = {
  en: string;
  ar: string;
  /** a Latin key line printed under the Arabic, so an RTL sentence is never split by a setting name */
  key?: string;
};

/** The words for a slip that is not a submitted e-receipt; null when it is one (state ok). */
export function etaNoticeText(eta: ReceiptEta | undefined | null): EtaNoticeText | null {
  const state = (eta?.state || '').trim().toLowerCase();
  if (!state || state === 'ok') return null;
  if (state === 'disabled') {
    return {
      en: 'E-invoice: switched off in settings. This slip is NOT an e-receipt.',
      ar: 'الإيصال الإلكتروني مقفول من الإعدادات. الورقة دي مش فاتورة إلكترونية.',
    };
  }
  if (state === 'missing') {
    return {
      en: 'E-invoice: not configured. Nothing was submitted.',
      ar: 'الإيصال الإلكتروني: ناقص إعداد. مفيش حاجة اتبعتت.',
      key: `Missing: ${(eta?.detail || '').trim() || 'settings'}`,
    };
  }
  const status = (eta?.etaStatus || '').trim().toLowerCase();
  if (status === 'failed') {
    return {
      en: 'E-invoice: submission failed. This slip is NOT an e-receipt.',
      ar: 'الإيصال الإلكتروني: الإرسال فشل. الورقة دي مش فاتورة إلكترونية.',
    };
  }
  if (status === 'queued' || status === 'submitted') {
    return {
      en: 'E-invoice: in the queue, not accepted by ETA yet.',
      ar: 'الإيصال الإلكتروني: في طابور الإرسال، لسه ما اتقبلش من الضرايب.',
    };
  }
  return {
    en: 'E-invoice: not submitted.',
    ar: 'الإيصال الإلكتروني: ما اتبعتش.',
  };
}

export default function ReceiptEtaNotice({ eta, lang = 'ar' }: { eta: ReceiptEta | undefined | null; lang?: 'ar' | 'en' }): ReactNode {
  const text = etaNoticeText(eta);
  if (!text) return null;
  // One paper, one language: a slip is printed in the till's language, and a bilingual box inside an Arabic slip
  // splits the one sentence the customer must read into two, each with the other's alignment.
  const ar = lang === 'ar';
  return (
    <div
      className="eta-notice"
      dir={ar ? 'rtl' : 'ltr'}
      style={{
        border: '2px solid #B91C1C',
        background: '#FEF2F2',
        color: '#B91C1C',
        borderRadius: 3,
        padding: '4px 5px',
        margin: '6px 0',
        textAlign: ar ? 'right' : 'left',
      }}
      data-eta-state={(eta?.state || '').trim().toLowerCase()}
    >
      <div style={{ fontSize: 9, fontWeight: 800, lineHeight: 1.35 }}>{ar ? text.ar : text.en}</div>
      {text.key ? (
        <div dir="ltr" style={{ fontSize: 7.5, fontWeight: 600, lineHeight: 1.3, marginTop: 2, textAlign: ar ? 'right' : 'left' }}>
          {text.key}
        </div>
      ) : null}
    </div>
  );
}
