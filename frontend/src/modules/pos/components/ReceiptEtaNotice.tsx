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
  /** ok | disabled | missing | queued | blocked | pending, from /api/einvoice/sales/{id}/payload */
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
  // A receipt still in the outbox has not reached the tax authority, so the slip says so and names the way out: the
  // number on the paper is the invoice number, and the QR can be asked for once the receipt has been sent (#1837).
  if (state === 'queued') {
    return {
      en: 'E-invoice: not sent to the tax authority yet. It will be sent - ask for a reprint and the QR will be on it.',
      ar: 'الإيصال الإلكتروني لسه ما اتبعتش للمصلحة — هيتبعت، وتقدر تطلبه مطبوع تاني بالـQR بعد كده.',
    };
  }
  if (state === 'blocked') {
    // the reason is a server string, often English: it prints on its own line under the Arabic, never inside it
    return {
      en: 'E-invoice: NOT sent. The reason is printed below - fix it and reprint.',
      ar: 'الإيصال الإلكتروني ما اتبعتش. السبب مطبوع تحت — صلّحه واطبع الورقة تاني.',
      key: `Reason: ${(eta?.detail || '').trim() || 'not recorded'}`,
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
      en: 'E-invoice: not sent to the tax authority yet. It will be sent - ask for a reprint and the QR will be on it.',
      ar: 'الإيصال الإلكتروني لسه ما اتبعتش للمصلحة — هيتبعت، وتقدر تطلبه مطبوع تاني بالـQR بعد كده.',
    };
  }
  return {
    en: 'E-invoice: not submitted.',
    ar: 'الإيصال الإلكتروني: ما اتبعتش.',
  };
}

export default function ReceiptEtaNotice({ eta }: { eta: ReceiptEta | undefined | null }): ReactNode {
  const text = etaNoticeText(eta);
  if (!text) return null;
  return (
    <div
      className="eta-notice"
      dir="ltr"
      style={{
        border: '2px solid #B91C1C',
        background: '#FEF2F2',
        color: '#B91C1C',
        borderRadius: 3,
        padding: '4px 5px',
        margin: '6px 0',
        textAlign: 'left',
      }}
      data-eta-state={(eta?.state || '').trim().toLowerCase()}
    >
      <div style={{ fontSize: 9, fontWeight: 800, lineHeight: 1.25 }}>{text.en}</div>
      <div dir="rtl" style={{ fontSize: 9, fontWeight: 800, lineHeight: 1.35, textAlign: 'right', marginTop: 2 }}>
        {text.ar}
      </div>
      {text.key ? (
        <div dir="ltr" style={{ fontSize: 7.5, fontWeight: 600, lineHeight: 1.3, marginTop: 2, textAlign: 'left' }}>
          {text.key}
        </div>
      ) : null}
    </div>
  );
}
