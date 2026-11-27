import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { AppProvider } from '../context/AppContext';
import { SetPinModal } from './SetPinModal';

describe('SetPinModal accessibility', () => {
  it('is a labelled dialog, focuses the first field, closes on Escape', () => {
    const onClose = vi.fn();
    render(<AppProvider><SetPinModal onClose={onClose} /></AppProvider>);
    const dlg = screen.getByRole('dialog');
    expect(dlg.getAttribute('aria-labelledby')).toBe('pin-title');
    expect(document.activeElement?.getAttribute('type')).toBe('password');
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});
