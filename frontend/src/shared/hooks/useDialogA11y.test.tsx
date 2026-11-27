import React, { useState } from 'react';
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { useDialogA11y } from '@/shared/hooks/useDialogA11y';

const Demo = ({ onClose, withField = true }: { onClose: () => void; withField?: boolean }) => {
  const ref = useDialogA11y<HTMLDivElement>(onClose);
  return (
    <div>
      <button>outside-before</button>
      <div ref={ref} role="dialog" aria-modal="true" aria-label="demo">
        <button>first-btn</button>
        {withField && <input aria-label="field" />}
        <button>last-btn</button>
      </div>
      <button>outside-after</button>
    </div>
  );
};

describe('useDialogA11y', () => {
  it('focuses the first field on open, or the first focusable when there is none', () => {
    const { unmount } = render(<Demo onClose={() => {}} />);
    expect(document.activeElement).toBe(screen.getByLabelText('field'));
    unmount();
    render(<Demo onClose={() => {}} withField={false} />);
    expect(document.activeElement).toBe(screen.getByText('first-btn'));
  });

  it('closes on Escape and gives focus back to the opener', () => {
    const onClose = vi.fn();
    const App = () => {
      const [open, setOpen] = useState(false);
      return (
        <div>
          <button onClick={() => setOpen(true)}>open</button>
          {open && <Demo onClose={() => { onClose(); setOpen(false); }} />}
        </div>
      );
    };
    render(<App />);
    const opener = screen.getByText('open');
    opener.focus();
    fireEvent.click(opener);
    expect(screen.getByRole('dialog')).toBeTruthy();
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(document.activeElement).toBe(opener);
  });

  it('traps Tab and Shift+Tab inside the dialog', () => {
    render(<Demo onClose={() => {}} />);
    const first = screen.getByText('first-btn');
    const field = screen.getByLabelText('field');
    const last = screen.getByText('last-btn');

    // Tab from the last focusable wraps to the first
    last.focus();
    fireEvent.keyDown(document, { key: 'Tab' });
    expect(document.activeElement).toBe(first);

    // Shift+Tab from the first wraps to the last
    fireEvent.keyDown(document, { key: 'Tab', shiftKey: true });
    expect(document.activeElement).toBe(last);

    // focus that escaped outside is pulled back in on Tab
    (screen.getByText('outside-after') as HTMLElement).focus();
    fireEvent.keyDown(document, { key: 'Tab' });
    expect(document.activeElement).toBe(first);

    // normal moves inside are not hijacked
    field.focus();
    fireEvent.keyDown(document, { key: 'Tab' });
    expect(document.activeElement).toBe(field); // browser would move to last-btn; handler stays out of the way
  });
});
