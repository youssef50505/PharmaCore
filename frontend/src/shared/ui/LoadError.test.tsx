import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { AppProvider } from '@/shared/state/AppContext';
import { LoadError } from '@/shared/ui/LoadError';

describe('LoadError', () => {
  it('shows the Arabic default copy and fires onRetry', () => {
    localStorage.setItem('pharmacore_lang', 'ar');
    const onRetry = vi.fn();
    render(<AppProvider><LoadError onRetry={onRetry} /></AppProvider>);
    expect(screen.getByRole('alert').textContent).toContain('تعذر تحميل البيانات');
    fireEvent.click(screen.getByRole('button', { name: 'إعادة المحاولة' }));
    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  it('shows the English copy in English locale and keeps a custom label', () => {
    localStorage.setItem('pharmacore_lang', 'en');
    render(<AppProvider><LoadError onRetry={() => {}} label="Could not load the digest. Try again." /></AppProvider>);
    expect(screen.getByRole('alert').textContent).toContain('Could not load the digest');
    expect(screen.getByRole('button', { name: 'Retry' })).toBeTruthy();
    localStorage.setItem('pharmacore_lang', 'ar');
  });
});
