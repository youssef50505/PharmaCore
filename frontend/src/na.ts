// Shows "N/A" when a value is missing or blank (display only, never for numbers).
export const na = (v: unknown): string => {
  if (v === null || v === undefined) return 'N/A';
  const s = String(v).trim();
  return s === '' ? 'N/A' : s;
};
