import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { act, render, screen } from '@testing-library/react';
import { AppProvider, useApp } from '@/shared/state/AppContext';

const REFUSAL = 'الأشرطة لا تزيد عن عدد أشرطة العلبة (٢). اكتب علبة بدل كده.';

const Twice = () => {
  const { notify } = useApp();
  React.useEffect(() => { notify(REFUSAL, 'error'); notify(REFUSAL, 'error'); }, [notify]);
  return null;
};
const Once = () => {
  const { notify } = useApp();
  React.useEffect(() => { notify(REFUSAL, 'error'); }, [notify]);
  return null;
};

describe('the toast stack over the till (#1851, #1852)', () => {
  it('says one refusal once, however many validators report it', () => {
    render(<AppProvider><Twice /></AppProvider>);
    // two identical sentences read as two separate problems and cover twice the tender bar
    expect(screen.getAllByText(REFUSAL)).toHaveLength(1);
  });

  it('sits above the tender bar instead of on it', () => {
    render(<AppProvider><Once /></AppProvider>);
    const stack = document.querySelector('[data-toast-layer="corner"]') as HTMLElement;
    // the bar publishes its height; the stack clears it by its own margin, so the change due stays readable
    expect(stack.style.bottom).toBe('calc(var(--tender-bar-h, 0px) + 1rem)');
  });
});

// The same refusal twice is one toast, but its life starts from the last attempt (#1852): a cashier scanning the same
// wrong strip again must not watch the message vanish while they are still trying. Measured before the fix: the toast
// left 3194ms after the second refusal, because the timer still belonged to the first one.
describe('a repeated refusal keeps the toast alive (#1852)', () => {
  it('restarts the toast\'s life on every repeat instead of counting from the first', () => {
    vi.useFakeTimers();
    let notify: ((m: string, t?: 'error' | 'info' | 'success') => void) | null = null;
    const Grab = () => {
      notify = useApp().notify;
      return null;
    };
    render(<AppProvider><Grab /></AppProvider>);
    act(() => { notify?.(REFUSAL, 'error'); });
    act(() => { vi.advanceTimersByTime(673); });
    act(() => { notify?.(REFUSAL, 'error'); });
    // 4000ms after the first refusal, 3327 after the second: the old timer would have taken the toast away at 3800
    act(() => { vi.advanceTimersByTime(3327); });
    expect(screen.getAllByText(REFUSAL), 'the toast left while the cashier was still scanning').toHaveLength(1);
    // and it still goes away on its own, once the last attempt is old
    act(() => { vi.advanceTimersByTime(500); });
    expect(screen.queryAllByText(REFUSAL)).toHaveLength(0);
    vi.useRealTimers();
  });
});
