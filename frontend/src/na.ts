// Shows a dash-style placeholder when a value is missing or blank (display only, never for numbers).
// Arabic UI (the default) shows "غير متاح"; English shows "N/A".
const placeholder = () => (localStorage.getItem('pharmacore_lang') === 'en' ? 'N/A' : 'غير متاح');
export const na = (v: unknown): string => {
  if (v === null || v === undefined) return placeholder();
  const s = String(v).trim();
  return s === '' ? placeholder() : s;
};
