import React from 'react';
import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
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
