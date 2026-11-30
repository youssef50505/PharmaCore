/** API chart labels are English month/day or month/year buckets. */
export function formatChartLabel(label: string, lang: string): string {
  const date = new Date(label.length > 6 ? label : `${label} 2000`);
  return lang === 'ar' && /^(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) \d+$/.test(label) && !isNaN(+date)
    ? date.toLocaleDateString('ar-EG', { month: 'short', [label.length > 6 ? 'year' : 'day']: 'numeric' })
    : label;
}

