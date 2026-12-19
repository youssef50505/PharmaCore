/**
 * The stacking order of the app's floating layers, in one place.
 *
 * A toast reports something that already happened; a dialog is the thing the person is working in, and its action row
 * has to stay reachable. So the toast layer sits below the dialog layer. The welcome toast used to land on the
 * medicines dialog's Save button at 1024x768, because both layers were the same z-index and the toast renders last.
 */
export const TOAST_LAYER = 'z-40';
export const DIALOG_LAYER = 'z-50';
/** A toast raised while a dialog is open is shown inside the dialog, above its backdrop and its panel. */
export const DIALOG_TOAST_LAYER = 'z-[55]';
