import React, { ReactNode } from 'react';
import { useApp } from '@/shared/state/AppContext';

/** The seller block a printed e-receipt carries (Law 206/2020 art. 37, exec regs art. 42): who sold it, where, under
 *  which registration and from which till. */
export type SlipEtaIdentity = {
  seller_name?: string;
  address?: string;
  rin?: string;
  branch_code?: string;
  pos_serial?: string;
};

/**
 * The e-receipt block every paper the customer takes home prints: the seller identity, the document's own UUID and the
 * QR with its caption.
 *
 * One component for the sale slip and the return voucher (#1827): the voucher was printing none of it while the A4 PDF
 * printed all of it, so the paper in the customer's hand named no UUID and carried no code. Two papers, one block, so
 * they cannot drift apart again.
 */
export default function ReceiptEtaBlock({
  etaIdentity,
  etaUuid,
  qrSlot,
}: {
  etaIdentity?: SlipEtaIdentity | null;
  etaUuid?: string;
  qrSlot?: ReactNode;
}): ReactNode {
  const { lang } = useApp();
  const L = (ar: string, en: string) => (lang === 'ar' ? ar : en);
  if (!etaIdentity && !etaUuid && !qrSlot) return null;
  return (
    <>
          {etaIdentity && (
            <div
              className="pt-2 border-t border-dashed border-slate-300 text-[10px] text-slate-600 space-y-0.5"
              dir={lang === 'ar' ? 'rtl' : 'ltr'}
              data-testid="eta-identity"
            >
              {etaIdentity.address && <div>{etaIdentity.address}</div>}
              {etaIdentity.rin && (
                <div>
                  {L('رقم التسجيل الضريبي', 'Tax registration')}: <bdi dir="ltr">{etaIdentity.rin}</bdi>
                </div>
              )}
              {etaIdentity.branch_code && (
                <div>
                  {L('كود الفرع', 'Branch code')}: <bdi dir="ltr">{etaIdentity.branch_code}</bdi>
                </div>
              )}
              {etaIdentity.pos_serial && (
                <div>
                  {L('سيريال الكاشير', 'POS serial')}: <bdi dir="ltr">{etaIdentity.pos_serial}</bdi>
                </div>
              )}
            </div>
          )}
          {(qrSlot || etaUuid) && (
            <div className="pt-2 border-t border-dashed border-slate-200 flex flex-col items-center gap-1">
              {/* The UUID is the reference an inspector and the pharmacy both use to find this sale at ETA, so
                  it prints as soon as the receipt has one - a QR alone is not something anyone can type in. */}
              {etaUuid ? (
                <div className="text-center" data-testid="eta-uuid" dir="ltr">
                  <div className="text-[9px] font-semibold text-slate-500">
                    {L('رقم الإيصال الإلكتروني', 'E-invoice UUID')}
                  </div>
                  {/* split where it is meant to be split (36 + 28), not wherever the 80mm line happens to end:
                      the same two lines on every printer, and the reader can read the number out in halves */}
                  <div className="text-[8.5px] font-mono text-slate-600 break-all">
                    {etaUuid.length > 36 ? `${etaUuid.slice(0, 36)} ${etaUuid.slice(36)}` : etaUuid}
                  </div>
                </div>
              ) : null}
              {qrSlot}
            </div>
          )}
    </>
  );
}
