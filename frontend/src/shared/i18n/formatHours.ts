const toArabicDigits = (s: string) => s.replace(/\d/g, (d) => '٠١٢٣٤٥٦٧٨٩'[Number(d)]);

/** "1h 05m" / "١س ٠٥د". Rounds the total minutes first so 1.999h is "2h 00m", never "1h 60m". */
export function formatHours(hours: number, ar: boolean): string {
  const total = Math.max(0, Math.round((Number.isFinite(hours) ? hours : 0) * 60));
  const h = Math.floor(total / 60);
  const m = String(total % 60).padStart(2, '0');
  return ar ? toArabicDigits(`${h}س ${m}د`) : `${h}h ${m}m`;
}
