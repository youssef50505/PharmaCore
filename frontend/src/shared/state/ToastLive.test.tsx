import React from 'react';
import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import { AppProvider, useApp } from '@/shared/state/AppContext';

const Probe = () => {
  const { notify } = useApp();
  React.useEffect(() => { notify('failed', 'error'); }, [notify]);
  return null;
};

describe('toast live region', () => {
  it('announces toasts politely and errors as alerts', () => {
    render(<AppProvider><Probe /></AppProvider>);
    expect(screen.getByRole('status').getAttribute('aria-live')).toBe('polite');
    expect(screen.getByRole('alert').textContent).toBe('failed');
  });
});
