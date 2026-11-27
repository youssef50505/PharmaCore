// Deep links: the page a person is on lives in the URL hash, so a refresh or a desktop reload
// reopens the same screen instead of the dashboard.
import React from 'react';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import { AppProvider, useApp } from '@/shared/state/AppContext';

const Probe: React.FC = () => {
  const { page, setPage } = useApp();
  return (
    <div>
      <span data-testid="page">{page}</span>
      <button onClick={() => setPage('pos')}>go-pos</button>
    </div>
  );
};

beforeEach(() => {
  localStorage.clear();
  window.history.replaceState(null, '', '/');
});

afterEach(() => {
  cleanup();
});

describe('page deep links', () => {
  it('opens the page named in the hash on a fresh load', () => {
    window.history.replaceState(null, '', '/#/finance');
    render(<AppProvider><Probe /></AppProvider>);
    expect(screen.getByTestId('page').textContent).toBe('finance');
  });

  it('writes the hash when the app changes page', async () => {
    render(<AppProvider><Probe /></AppProvider>);
    expect(screen.getByTestId('page').textContent).toBe('dashboard');
    await act(async () => {
      screen.getByText('go-pos').click();
    });
    expect(screen.getByTestId('page').textContent).toBe('pos');
    expect(window.location.hash).toBe('#/pos');
  });

  it('follows the hash when the address bar changes (back button, pasted link)', async () => {
    render(<AppProvider><Probe /></AppProvider>);
    act(() => {
      window.location.hash = '#/customers';
    });
    await waitFor(() => expect(screen.getByTestId('page').textContent).toBe('customers'));
  });

  it('ignores a hash that is not a page', async () => {
    render(<AppProvider><Probe /></AppProvider>);
    act(() => {
      window.location.hash = '#/not-a-page';
    });
    await new Promise((r) => setTimeout(r, 20));
    expect(screen.getByTestId('page').textContent).toBe('dashboard');
  });
});
