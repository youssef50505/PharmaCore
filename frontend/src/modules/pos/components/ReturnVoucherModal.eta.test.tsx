import React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { ReturnVoucherModal, ReturnVoucherData } from '@/modules/pos/components/ReturnVoucherModal';

/** The paper the customer takes home after a return carries the return's own e-receipt block (#1827).
 *
 *  The return is a document of its own at ETA - its own UUID, its own QR, referencing the sale - and the A4 PDF printed
 *  all of it while the thermal voucher printed none: no seller identity, no UUID, no code, no notice. A customer who
 *  asked for the e-receipt of a return held a piece of paper that named nothing.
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
  items: [{ medicine_name_en: 'Panadol Extra', medicine_name_ar: 'بنادول إكسترا', unit: 'strip', quantity: 3, amount: 45 }],
};

const UUID = '58f388cb0e1c4a2b9d3e5f60718293a4b5c6d7e8f90a1b2c3d4e5f60718293a4';

const IDENTITY = { seller_name: 'صيدلية النور', address: 'El Geish, 12, Ismailia, Ismailia', rin: '774552901', branch_code: '0', pos_serial: 'POS-1' };

const setup = (props: Record<string, unknown> = {}) =>
  render(
    <AppProvider>
      <ReturnVoucherModal ret={RET} shop={{ pharmacy_name_en: 'PharmaCore' }} onClose={() => {}} {...props} />
    </AppProvider>
  );

describe('ReturnVoucherModal e-receipt block', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('pharmacore_lang', 'ar');
  });

  it('prints the seller identity the return was issued under', () => {
    setup({ etaUuid: UUID, etaIdentity: IDENTITY });
    const identity = screen.getByTestId('eta-identity');
    expect(identity.textContent).toContain('El Geish, 12, Ismailia, Ismailia');
    expect(identity.textContent).toContain('774552901');
    expect(identity.textContent).toContain('POS-1');
  });

  it('prints the return\'s own UUID, split where the slip splits it', () => {
    setup({ etaUuid: UUID, etaIdentity: IDENTITY });
    const uuid = screen.getByTestId('eta-uuid');
    // the same break the sale slip prints (#1826 follow-up): four lines of sixteen, not wherever the roll ends
    const chunks = Array.from(uuid.querySelectorAll('bdi')).map((l) => l.textContent || '');
    expect(chunks).toEqual([0, 1, 2, 3].map((i) => UUID.slice(i * 16, i * 16 + 16)));
    expect(chunks.join('')).toBe(UUID);
  });

  it('prints the QR with its caption, and the notice when the return is not an e-receipt yet', () => {
    setup({
      etaUuid: UUID,
      etaIdentity: IDENTITY,
      etaNotice: <div className="eta-notice">E-invoice: not submitted yet.</div>,
      qrSlot: (
        <div className="text-center">
          <img src="data:image/png;base64,AAAA" alt="QR الإيصال الإلكتروني" className="w-24 h-24 mx-auto rounded" />
          <div className="text-[9px] text-slate-400 mt-0.5 whitespace-nowrap">إيصال إلكتروني — ETA</div>
        </div>
      ),
    });
    expect(document.querySelector('.eta-notice')).not.toBeNull();
    expect(screen.getByRole('img', { name: 'QR الإيصال الإلكتروني' })).toBeInTheDocument();
    expect(screen.getByText('إيصال إلكتروني — ETA')).toBeInTheDocument();
  });

  it('prints no e-receipt block at all when the return has nothing to prove', () => {
    setup();
    expect(screen.queryByTestId('eta-identity')).toBeNull();
    expect(screen.queryByTestId('eta-uuid')).toBeNull();
  });
});
