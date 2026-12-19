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

  it("says sending is switched off, in the slip's own language only", () => {
    // one paper, one language: an Arabic slip carries the Arabic sentence and no English block above it
    const ar = render(<ReceiptEtaNotice eta={{ state: 'disabled', etaStatus: 'pending_config' }} lang="ar" />);
    expect(screen.getByText(/مقفول من الإعدادات/)).toBeTruthy();
    expect(screen.queryByText(/switched off in settings/i)).toBeNull();
    expect(ar.container.querySelector('.eta-notice')?.getAttribute('dir')).toBe('rtl');
    ar.unmount();
    const en = render(<ReceiptEtaNotice eta={{ state: 'disabled', etaStatus: 'pending_config' }} lang="en" />);
    expect(screen.getByText(/switched off in settings/i)).toBeTruthy();
    expect(screen.queryByText(/مقفول من الإعدادات/)).toBeNull();
    expect(en.container.querySelector('.eta-notice')?.getAttribute('dir')).toBe('ltr');
    expect(screen.queryByText(/Missing:/)).toBeNull();
  });

  it('names the missing setting on its own Latin line under the Arabic', () => {
    const { container } = render(
      <ReceiptEtaNotice eta={{ state: 'missing', detail: 'tax_number', etaStatus: 'pending_config' }} lang="ar" />,
    );
    expect(screen.getByText(/ناقص إعداد/)).toBeTruthy();
    expect(screen.queryByText(/not configured/i)).toBeNull();
    const key = screen.getByText('Missing: tax_number');
    expect(key.getAttribute('dir')).toBe('ltr');
    expect(key.parentElement?.getAttribute('dir')).toBe('rtl');
    // the Arabic sentence itself never carries the Latin key
    expect(screen.getByText(/ناقص إعداد/).textContent).not.toContain('tax_number');
    expect(container.querySelector('.eta-notice')).toBeTruthy();
  });

  it('tells a failed submission from one still waiting in the queue', () => {
    expect(etaNoticeText({ state: 'pending', etaStatus: 'failed' })?.en).toMatch(/failed/i);
    expect(etaNoticeText({ state: 'pending', etaStatus: 'queued' })?.en).toMatch(/queue/i);
    expect(etaNoticeText({ state: 'pending', etaStatus: '' })?.en).toMatch(/not submitted/i);
  });
});
