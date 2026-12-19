import { useEffect, useState } from 'react';
import { DialogBox, openDialogBox } from './dialogPresence';

/** Same place on screen? Keeps the measured box stable so a poll only re-renders when the dialog actually moved. */
function sameBox(a: DialogBox | null, b: DialogBox | null): boolean {
  if (a === b) return true;
  if (!a || !b) return false;
  return a.top === b.top && a.left === b.left && a.width === b.width && a.height === b.height;
}

/**
 * Follows the open dialog while a toast is on screen. Measured rather than derived: dialogs are plain overlays that
 * nothing registers, and they move when the window is resized, so the box is re-read while it matters.
 */
export function useDialogBox(active: boolean): DialogBox | null {
  const [box, setBox] = useState<DialogBox | null>(null);

  useEffect(() => {
    if (!active) {
      setBox(null);
      return;
    }
    const measure = () => {
      const next = openDialogBox();
      setBox((prev) => (sameBox(prev, next) ? prev : next));
    };
    measure();
    const timer = window.setInterval(measure, 500);
    window.addEventListener('resize', measure);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener('resize', measure);
    };
  }, [active]);

  return box;
}
