import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { IdempotencyBanner, refusalOf, resendConfirmation } from '@/shared/ui/IdempotencyBanner';

const AR_UNKNOWN = 'المحاولة السابقة بالمفتاح ده لسه مش معروف إذا اتنفذت ولا لأ، وممكن تكون اتسجلت. راجع المستند قبل ما تبعت تاني.';

function show(ui: React.ReactElement) {
  return render(<AppProvider>{ui}</AppProvider>);
}

describe('IdempotencyBanner', () => {
  it('stays on screen with the server sentence verbatim, and never hides itself', () => {
    show(<IdempotencyBanner kind="unknown" message={AR_UNKNOWN} onReview={() => {}} />);
    const banner = screen.getByTestId('idempotency-banner');
    expect(banner).toHaveTextContent(AR_UNKNOWN);
    expect(banner).toHaveAttribute('role', 'alert');
    expect(banner).toBeVisible();
  });

  it('offers the review action and calls it', () => {
    const onReview = vi.fn();
    show(<IdempotencyBanner kind="unknown" message={AR_UNKNOWN} onReview={onReview} reviewLabel="راجع المستند" />);
    fireEvent.click(screen.getByRole('button', { name: /راجع المستند/ }));
    expect(onReview).toHaveBeenCalledTimes(1);
  });

  it('marks the submit button as waiting while the first call is still running', () => {
    show(<IdempotencyBanner kind="in-progress" message="الطلب ده بيتنفذ دلوقتي. استنى لحظة وجرّب تاني." disableSubmit />);
    expect(screen.getByTestId('idempotency-banner')).toHaveAttribute('data-disable-submit', 'true');
  });

  it('does not offer a review action when there is nowhere to go', () => {
    show(<IdempotencyBanner kind="recorded" message="الطلب ده اتسجل قبل كده. راجع آخر بيعة أو دفعة قبل ما تعيد." />);
    expect(screen.queryByRole('button')).toBeNull();
  });
});

describe('refusalOf', () => {
  it('maps the three codes and keeps the server sentence', () => {
    expect(refusalOf({ code: 'idempotency_request_in_progress', message: 'a' })).toEqual({ kind: 'in-progress', message: 'a' });
    expect(refusalOf({ code: 'idempotency_key_reused', message: 'b' })).toEqual({ kind: 'recorded', message: 'b' });
    // the server's retry_path is an API path, not a screen: no button is offered for it
    expect(refusalOf({ code: 'idempotency_outcome_unknown', message: 'c', retryPath: '/api/suppliers/payments' }))
      .toEqual({ kind: 'unknown', message: 'c' });
  });

  it('leaves ordinary refusals alone', () => {
    expect(refusalOf({ code: 'stock_insufficient', message: 'x' })).toBeNull();
    expect(refusalOf(null)).toBeNull();
    expect(refusalOf(new Error('boom'))).toBeNull();
  });
});

describe('resendConfirmation', () => {
  it('asks once, in the reader language', () => {
    expect(resendConfirmation(true)).toContain('ممكن تكون اتسجلت');
    expect(resendConfirmation(false)).toContain('may already be recorded');
  });
});
