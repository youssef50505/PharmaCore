/**
 * The browser's own validation bubbles, in the product's language.
 *
 * A `<input required>` that is left empty makes the browser print "Please fill out this field." in whatever language
 * the *browser* is set to, not the page. In an Arabic shop that is the one sentence a cashier reads in English, at the
 * exact moment they are trying to save something.
 *
 * The message is set at the moment the browser is about to speak (the `invalid` event, captured on the document so it
 * runs before any field's own handler) and cleared as soon as the person types. A field that already sets its own
 * Arabic message - the receive form does, per field - keeps it, because its handler runs after this one.
 */
const AR = {
  valueMissing: (l: string) => (l ? `املا «${l}» الأول.` : 'الحقل ده مطلوب.'),
  typeMismatch: (l: string) => (l ? `«${l}» مش بالشكل المطلوب.` : 'القيمة اللي كتبتها مش بالشكل المطلوب.'),
  patternMismatch: (l: string) => (l ? `«${l}» شكله مش مظبوط.` : 'الشكل مش مظبوط.'),
  tooShort: (l: string) => (l ? `«${l}» قصير أوي.` : 'القيمة قصيرة أوي.'),
  tooLong: (l: string) => (l ? `«${l}» طويل أوي.` : 'القيمة طويلة أوي.'),
  rangeUnderflow: (l: string) => (l ? `«${l}» أقل من الحد المسموح.` : 'الرقم أقل من الحد المسموح.'),
  rangeOverflow: (l: string) => (l ? `«${l}» أكبر من الحد المسموح.` : 'الرقم أكبر من الحد المسموح.'),
  stepMismatch: (l: string) => (l ? `«${l}» لازم يكون من مضاعفات الخطوة المسموحة.` : 'الرقم مش من مضاعفات الخطوة المسموحة.'),
  badInput: (l: string) => (l ? `«${l}» فيه حروف مش مسموحة.` : 'القيمة فيها حروف مش مسموحة.'),
  fallback: (l: string) => (l ? `راجع «${l}».` : 'راجع الحقل ده.'),
};

const EN = {
  valueMissing: (l: string) => (l ? `Fill in "${l}" first.` : 'This field is required.'),
  typeMismatch: (l: string) => (l ? `"${l}" is not in the right shape.` : 'That value is not in the right shape.'),
  patternMismatch: (l: string) => (l ? `"${l}" does not match the expected pattern.` : 'That does not match the expected pattern.'),
  tooShort: (l: string) => (l ? `"${l}" is too short.` : 'That value is too short.'),
  tooLong: (l: string) => (l ? `"${l}" is too long.` : 'That value is too long.'),
  rangeUnderflow: (l: string) => (l ? `"${l}" is below the allowed minimum.` : 'That number is below the allowed minimum.'),
  rangeOverflow: (l: string) => (l ? `"${l}" is above the allowed maximum.` : 'That number is above the allowed maximum.'),
  stepMismatch: (l: string) => (l ? `"${l}" must be a multiple of the allowed step.` : 'That number is not a multiple of the allowed step.'),
  badInput: (l: string) => (l ? `"${l}" has characters that are not allowed.` : 'That value has characters that are not allowed.'),
  fallback: (l: string) => (l ? `Check "${l}".` : 'Check this field.'),
};

const currentLang = () =>
  typeof localStorage !== 'undefined' && localStorage.getItem('pharmacore_lang') === 'en' ? 'en' : 'ar';

/** The visible name of a field: its aria-label, its <label for>, the label wrapping it, or its placeholder. */
export function fieldLabel(el: HTMLElement): string {
  const aria = el.getAttribute('aria-label');
  if (aria) return aria.trim();
  const id = el.getAttribute('id');
  if (id && typeof CSS !== 'undefined' && CSS.escape) {
    const forLabel = document.querySelector(`label[for="${CSS.escape(id)}"]`);
    if (forLabel?.textContent) return forLabel.textContent.replace(/\s+/g, ' ').trim().slice(0, 40);
  }
  const wrap = el.closest('label');
  if (wrap?.textContent) return wrap.textContent.replace(/\s+/g, ' ').trim().slice(0, 40);
  const ph = el.getAttribute('placeholder');
  return ph ? ph.trim().slice(0, 40) : '';
}

/** The sentence the browser should say for this field right now. */
export function validityMessage(el: HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement): string {
  const v = el.validity;
  const table = currentLang() === 'ar' ? AR : EN;
  const label = fieldLabel(el);
  if (v.valueMissing) return table.valueMissing(label);
  if (v.typeMismatch) return table.typeMismatch(label);
  if (v.patternMismatch) return table.patternMismatch(label);
  if (v.tooShort) return table.tooShort(label);
  if (v.tooLong) return table.tooLong(label);
  if (v.rangeUnderflow) return table.rangeUnderflow(label);
  if (v.rangeOverflow) return table.rangeOverflow(label);
  if (v.stepMismatch) return table.stepMismatch(label);
  if (v.badInput) return table.badInput(label);
  return table.fallback(label);
}

const MARK = 'validityMsg';

/** Install once, at boot. Safe to call twice. */
export function installLocalizedValidity(): void {
  if (typeof document === 'undefined') return;
  const doc = document as unknown as { __validityInstalled?: boolean };
  if (doc.__validityInstalled) return;
  doc.__validityInstalled = true;

  // Capture phase: runs before a field's own onInvalid, so a hand-written message still wins.
  document.addEventListener(
    'invalid',
    (event) => {
      const el = event.target as HTMLElement | null;
      if (!el || !('validity' in el) || !('setCustomValidity' in el)) return;
      const field = el as HTMLInputElement;
      if (field.dataset[MARK]) return; // ours, or the field's own: leave it alone
      field.setCustomValidity(validityMessage(field));
      field.dataset[MARK] = '1';
    },
    true,
  );

  // As soon as the person fixes it, the field is clean again.
  const clear = (event: Event) => {
    const el = event.target as HTMLElement | null;
    if (!el || !('setCustomValidity' in el)) return;
    const field = el as HTMLInputElement;
    if (!field.dataset[MARK]) return;
    field.setCustomValidity('');
    delete field.dataset[MARK];
  };
  document.addEventListener('input', clear, true);
  document.addEventListener('change', clear, true);
}
