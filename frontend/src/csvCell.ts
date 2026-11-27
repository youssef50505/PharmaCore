// Same rule as the backend's sanitize_csv_cell: a cell that starts with = + - @ TAB or CR could run as a
// formula when the file is opened in Excel, so it gets a leading single quote. Plain numbers stay numbers.
const PLAIN_NUMBER = /^[+-]?\d+(\.\d+)?$/;

/** One CSV cell: formula-safe, wrapped in quotes, inner quotes doubled. */
export function csvCell(value: unknown): string {
  let s = String(value ?? '');
  if (s && '=+-@\t\r'.includes(s[0]) && !PLAIN_NUMBER.test(s)) s = `'${s}`;
  return `"${s.replace(/"/g, '""')}"`;
}
