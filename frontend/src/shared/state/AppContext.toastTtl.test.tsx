/**
 * A toast lives for the time its caller asks for (#2024 follow-up).
 *
 * Every toast used to get the same 3.8 seconds. A confirmation is fine with that; a stock refusal is not - the cashier
 * is still typing when it disappears, and a warning nobody saw is not a warning. `notify` now takes an optional `ttl`
 * and the default stays exactly where it was, so nothing that did not ask for longer changes.
 */
import React from 'react';
import { act, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AppProvider, useApp } from '@/shared/state/AppContext';

const Probe = ({ ttl }: { ttl?: number }) => {
  const { notify } = useApp();
  React.useEffect(() => { notify('Exceeds available non-expired stock', 'error', ttl); }, [notify, ttl]);
  return null;
};

const later = (ms: number) => act(() => { vi.advanceTimersByTime(ms); });

describe('the life of a toast', () => {
  beforeEach(() => { vi.useFakeTimers(); });
  afterEach(() => { vi.useRealTimers(); });

  it('stays up for the ttl the caller asked for', () => {
    render(<AppProvider><Probe ttl={5000} /></AppProvider>);
    expect(screen.getByRole('alert').textContent).toBe('Exceeds available non-expired stock');
    // past the old 3.8 s default, the cashier can still read it
    later(4200);
    expect(screen.queryByRole('alert')).not.toBeNull();
    later(900);
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('leaves the default life alone when no ttl is given', () => {
    render(<AppProvider><Probe /></AppProvider>);
    expect(screen.getByRole('alert')).not.toBeNull();
    later(3700);
    expect(screen.queryByRole('alert')).not.toBeNull();
    later(200);
    expect(screen.queryByRole('alert')).toBeNull();
  });
});
