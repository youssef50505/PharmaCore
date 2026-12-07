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
  /** the seller identity the invoice was issued with, frozen on the sale (#2025) */
  rin?: string;
  branch_code?: string;
  pos_serial?: string;
};

export type EtaNoticeText = {
  en: string;
  ar: string;
};

/** The words for a slip that is not a submitted e-receipt; null when it is one (state ok). */
export function etaNoticeText(eta: ReceiptEta | undefined | null): EtaNoticeText | null {
  const state = (eta?.state || '').trim().toLowerCase();
  if (!state || state === 'ok') return null;
  if (state === 'disabled') {
    // Same rule as the missing state: "switched off in settings" is the owner's information, not the customer's.
    // The slip carries only the part the customer needs - that this paper is not an e-receipt.
    return {
      en: 'This slip is not an e-receipt.',
      ar: 'الورقة دي مش فاتورة إلكترونية.',
    };
  }
  if (state === 'missing') {
    // The paper speaks to the customer, not to the owner: one short sentence, no setting names, no technical
    // detail. Which keys are missing belongs on the owner's screen (EInvoicePanel reads them from /api/einvoice/status),
    // never on a slip that leaves the shop.
    return {
      en: 'E-invoice: not sent yet.',
      ar: 'الإيصال الإلكتروني لم يُرسل بعد.',
    };
  }
  const status = (eta?.etaStatus || '').trim().toLowerCase();
  if (status === 'failed') {
    // "submission failed" is our problem, not the customer's: the slip only has to say what it is not.
    return {
      en: 'This slip is not an e-receipt.',
      ar: 'الورقة دي مش فاتورة إلكترونية.',
    };
  }
  if (status === 'queued' || status === 'submitted') {
    // A real fact for the customer - the invoice is on its way, nothing is missing - said without system words
    // ("queue") and without a promise the tax authority has not made.
    return {
      en: 'The e-invoice has not been accepted by the tax authority yet.',
      ar: 'الفاتورة الإلكترونية لسه ما اتقبلتش من الضرايب.',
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
    </div>
  );
}
