/** The slip says what the e-invoice is doing, and the three states are told apart in words (#1780). */
import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import ReceiptEtaNotice, { etaNoticeText } from './ReceiptEtaNotice';

describe('ReceiptEtaNotice', () => {
  it('prints nothing when the receipt is a real submitted e-receipt', () => {
    expect(etaNoticeText({ state: 'ok', etaStatus: 'valid' })).toBeNull();
    const { container } = render(<ReceiptEtaNotice eta={{ state: 'ok', etaStatus: 'valid' }} />);
    expect(container.querySelector('.eta-notice')).toBeNull();
  });

  it('tells the customer the slip is not an e-receipt, without naming the settings', () => {
    render(<ReceiptEtaNotice eta={{ state: 'disabled' }} lang="ar" />);
    expect(screen.getByText('الورقة دي مش فاتورة إلكترونية.')).toBeTruthy();
    // the owner's half of the sentence stays on the screen (EInvoicePanel), never on paper
    expect(screen.queryByText(/الإعدادات/)).toBeNull();
    expect(screen.queryByText(/switched off/i)).toBeNull();
  });

  it('never names a setting on the paper: the slip speaks to the customer only (#2025)', () => {
    render(
      <ReceiptEtaNotice eta={{ state: 'missing', detail: 'eta_branch_code, eta_pos_serial', etaStatus: 'pending_config' }} lang="ar" />,
    );
    expect(screen.getByText('الإيصال الإلكتروني لم يُرسل بعد.')).toBeTruthy();
    expect(screen.queryByText(/eta_branch_code/)).toBeNull();
    expect(screen.queryByText(/Missing:/)).toBeNull();
  });

  it('a failed submission tells the customer what the slip is not, never that our sending broke', () => {
    render(<ReceiptEtaNotice eta={{ state: 'pending', etaStatus: 'failed' }} lang="ar" />);
    expect(screen.getByText('الورقة دي مش فاتورة إلكترونية.')).toBeTruthy();
    expect(screen.queryByText(/فشل/)).toBeNull();
    expect(screen.queryByText(/failed/i)).toBeNull();
  });

  it('a queued or submitted receipt says the tax authority has not accepted it yet, without system words', () => {
    for (const etaStatus of ['queued', 'submitted']) {
      const { unmount } = render(<ReceiptEtaNotice eta={{ state: 'pending', etaStatus }} lang="ar" />);
      expect(screen.getByText('الفاتورة الإلكترونية لسه ما اتقبلتش من الضرايب.')).toBeTruthy();
      expect(screen.queryByText(/طابور/)).toBeNull();
      expect(screen.queryByText(/queue/i)).toBeNull();
      unmount();
    }
    // it stays distinct from the failed paper: "on its way" is not "not an e-receipt"
    expect(etaNoticeText({ state: 'pending', etaStatus: 'queued' })?.ar).not.toBe(
      etaNoticeText({ state: 'pending', etaStatus: 'failed' })?.ar,
    );
  });

  it('no state on the paper uses system language', () => {
    const forbidden = [/طابور/, /فشل/, /إعداد/, /Missing:/, /eta_/];
    for (const eta of [
      { state: 'disabled' },
      { state: 'missing', detail: 'eta_branch_code' },
      { state: 'pending', etaStatus: 'failed' },
      { state: 'pending', etaStatus: 'queued' },
      { state: 'pending', etaStatus: 'submitted' },
      { state: 'pending', etaStatus: '' },
    ]) {
      const text = etaNoticeText(eta as never);
      expect(text, JSON.stringify(eta)).not.toBeNull();
      for (const word of forbidden) {
        expect(text?.ar ?? '', `${JSON.stringify(eta)} ar ${word}`).not.toMatch(word);
        expect(text?.en ?? '', `${JSON.stringify(eta)} en ${word}`).not.toMatch(word);
      }
    }
  });
});
