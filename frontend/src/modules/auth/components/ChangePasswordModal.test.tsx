import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { ChangePasswordModal } from '@/modules/auth/components/ChangePasswordModal';

describe('ChangePasswordModal accessibility', () => {
  it('is a labelled modal dialog, focuses the first field and closes on Escape', () => {
    const onClose = vi.fn();
    render(<AppProvider><ChangePasswordModal onClose={onClose} /></AppProvider>);
    const dialog = screen.getByRole('dialog');
    expect(dialog.getAttribute('aria-modal')).toBe('true');
    expect(dialog.getAttribute('aria-labelledby')).toBe('pw-title');
    expect(document.activeElement).toBe(screen.getAllByLabelText(/Current password|كلمة المرور الحالية/)[0]);
    expect(screen.getByRole('button', { name: /Close|إغلاق/ })).toBeTruthy();
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});
