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

  it('says sending is switched off, not that the receipt is missing', () => {
    render(<ReceiptEtaNotice eta={{ state: 'disabled', etaStatus: 'pending_config' }} />);
    expect(screen.getByText(/switched off in settings/i)).toBeTruthy();
    expect(screen.getByText(/مقفول من الإعدادات/)).toBeTruthy();
    expect(screen.queryByText(/Missing:/)).toBeNull();
  });

  it('names the missing setting on its own Latin line under the Arabic', () => {
    const { container } = render(
      <ReceiptEtaNotice eta={{ state: 'missing', detail: 'tax_number', etaStatus: 'pending_config' }} />,
    );
    expect(screen.getByText(/not configured/i)).toBeTruthy();
    expect(screen.getByText(/ناقص إعداد/)).toBeTruthy();
    const key = screen.getByText('Missing: tax_number');
    expect(key.getAttribute('dir')).toBe('ltr');
    expect(key.parentElement?.getAttribute('dir')).toBe('ltr');
    // the Arabic sentence itself never carries the Latin key
    expect(screen.getByText(/ناقص إعداد/).textContent).not.toContain('tax_number');
    expect(container.querySelector('.eta-notice')).toBeTruthy();
  });

  it('tells a failed submission from one still waiting in the queue', () => {
    expect(etaNoticeText({ state: 'pending', etaStatus: 'failed' })?.en).toMatch(/failed/i);
    // #1837: a receipt in the outbox is "not sent yet", and the slip says it can be reprinted with the QR
    expect(etaNoticeText({ state: 'pending', etaStatus: 'queued' })?.en).toMatch(/not sent/i);
    expect(etaNoticeText({ state: 'queued' })?.ar).toMatch(/لسه ما اتبعتش للمصلحة/);
    expect(etaNoticeText({ state: 'blocked', detail: 'ETA rejected: 400' })?.key).toBe('Reason: ETA rejected: 400');
    expect(etaNoticeText({ state: 'pending', etaStatus: '' })?.en).toMatch(/not submitted/i);
  });
});
