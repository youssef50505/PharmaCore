/**
 * Where the open dialog is on screen, so a toast can be shown inside it instead of under its backdrop.
 *
 * The app's dialogs are plain full-screen overlays; they do not share a component, so the toast layer cannot be told
 * about them through props. It measures the topmost visible overlay instead: the first child of the overlay is the
 * dialog panel, and the toast is placed just under its title, which keeps it readable and clear of the action row at
 * the bottom.
 */
export interface DialogBox {
  top: number;
  left: number;
  width: number;
  height: number;
}

const OVERLAY_SELECTOR = '.fixed.inset-0';
/** Room left above the toast for the dialog's own title row. */
export const DIALOG_TOAST_TOP_GAP = 56;

function isVisible(el: HTMLElement): boolean {
  if (el.hasAttribute('hidden') || el.getAttribute('aria-hidden') === 'true') return false;
  const rect = el.getBoundingClientRect();
  return rect.width > 0 && rect.height > 0;
}

/** The panel of the topmost open dialog, measured, or null when no dialog is open. */
export function openDialogBox(): DialogBox | null {
  if (typeof document === 'undefined') return null;
  const overlays = Array.from(document.querySelectorAll<HTMLElement>(OVERLAY_SELECTOR)).filter(isVisible);
  const overlay = overlays[overlays.length - 1];
  if (!overlay) return null;
  const panel = (overlay.firstElementChild as HTMLElement | null) ?? overlay;
  const rect = panel.getBoundingClientRect();
  if (rect.width <= 0 || rect.height <= 0) return null;
  return { top: rect.top, left: rect.left, width: rect.width, height: rect.height };
}

/** Where the toast goes while that dialog is open: centred, just under the title. */
export function dialogToastPlacement(box: DialogBox): { top: number; left: number; width: number } {
  return {
    top: box.top + DIALOG_TOAST_TOP_GAP,
    left: box.left + box.width / 2,
    width: Math.max(200, Math.min(360, box.width - 48)),
  };
}
