import React from 'react';
import { useDialogA11y } from '@/shared/hooks/useDialogA11y';

/** Modal panel with dialog semantics, Escape-to-close and focus handling. */
export const DialogBox: React.FC<{
  onClose: () => void;
  labelledBy: string;
  className?: string;
  children: React.ReactNode;
}> = ({ onClose, labelledBy, className, children }) => {
  const ref = useDialogA11y<HTMLDivElement>(onClose);
  return (
    <div ref={ref} role="dialog" aria-modal="true" aria-labelledby={labelledBy} className={className}>
      {children}
    </div>
  );
};
