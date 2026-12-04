import React, { useEffect, useState } from 'react';
import { AlertOctagon, AlertTriangle, ChevronDown, ChevronUp, Info, Loader2, ShieldAlert } from 'lucide-react';
import { useApp } from '@/shared/state/AppContext';
import { formatNum } from '@/shared/i18n/i18n';

export interface ClinicalAlert {
  severity: 'critical' | 'warning' | 'info';
  code: string;
  rule_id?: string;
  title_ar: string;
  title_en: string;
  detail_ar: string;
  detail_en: string;
  medicine_ids: number[];
}

export interface ClinicalAlertsBannerProps {
  alerts: ClinicalAlert[];
  loading?: boolean;
  notice?: { en: string; ar: string };
  /** The check itself did not run (offline, a server error): say so instead of showing an empty banner. */
  failed?: boolean;
  onMedicineClick?: (medicineId: number) => void;
}

const STYLE_BY_SEVERITY = {
  critical: {
    container: 'bg-rose-50 border-rose-200 text-rose-900',
    badge: 'bg-rose-600 text-white',
    icon: AlertOctagon,
    iconColor: 'text-rose-600',
  },
  warning: {
    container: 'bg-amber-50 border-amber-200 text-amber-900',
    badge: 'bg-amber-500 text-white',
    icon: AlertTriangle,
    iconColor: 'text-amber-600',
  },
  info: {
    container: 'bg-sky-50 border-sky-200 text-sky-900',
    badge: 'bg-teal-600 text-white',
    icon: Info,
    iconColor: 'text-teal-600',
  },
} as const;

export const ClinicalAlertsBanner: React.FC<ClinicalAlertsBannerProps> = ({
  alerts,
  loading = false,
  notice,
  failed = false,
  onMedicineClick,
}) => {
  const { lang } = useApp();
  const L = (ar: string, en: string) => (lang === 'ar' ? ar : en);

  const criticalCount = alerts.filter((a) => a.severity === 'critical').length;
  const warningCount = alerts.filter((a) => a.severity === 'warning').length;
  const infoCount = alerts.filter((a) => a.severity === 'info').length;

  const [expanded, setExpanded] = useState(criticalCount > 0 || warningCount > 0);

  // alerts arrive after the first render (the cart changes), so a new critical or warning opens the banner here too
  useEffect(() => {
    if (criticalCount > 0 || warningCount > 0) setExpanded(true);
  }, [criticalCount, warningCount]);

  if (!loading && !failed && alerts.length === 0) return null;

  const topTone =
    criticalCount > 0
      ? 'border-rose-300 bg-rose-50/90 text-rose-900'
      : warningCount > 0 || failed
      ? 'border-amber-300 bg-amber-50/90 text-amber-900'
      : 'border-sky-200 bg-sky-50/90 text-sky-900';

  return (
    <div
      className={`rounded-2xl border px-3.5 py-2.5 text-xs transition-all ${topTone}`}
      dir={lang === 'ar' ? 'rtl' : 'ltr'}
    >
      <button
        type="button"
        onClick={() => setExpanded((prev) => !prev)}
        className="w-full flex items-center justify-between gap-2 cursor-pointer"
      >
        <div className="flex flex-wrap items-center gap-2">
          <ShieldAlert className="w-4 h-4 shrink-0" />
          <span className="font-bold">
            {L('فحص السلامة الإكلينيكية', 'Clinical Safety Check')}
          </span>
          {loading && <Loader2 className="w-3.5 h-3.5 animate-spin opacity-75" />}
          {criticalCount > 0 && (
            <span className="px-2 py-0.5 rounded-full text-[10px] font-extrabold bg-rose-600 text-white">
              {formatNum(criticalCount, lang)} {L('حرج', 'Critical')}
            </span>
          )}
          {warningCount > 0 && (
            <span className="px-2 py-0.5 rounded-full text-[10px] font-extrabold bg-amber-500 text-white">
              {formatNum(warningCount, lang)} {L('تحذير', 'Warning')}
            </span>
          )}
          {infoCount > 0 && (
            <span className="px-2 py-0.5 rounded-full text-[10px] font-extrabold bg-teal-600 text-white">
              {formatNum(infoCount, lang)} {L('معلومة', 'Info')}
            </span>
          )}
        </div>
        <span className="shrink-0 opacity-75">
          {expanded ? <ChevronUp className="w-4 h-4" /> : <ChevronDown className="w-4 h-4" />}
        </span>
      </button>

      {failed && (
        <div data-testid="clinical-check-failed" className="mt-2.5 flex items-start gap-1.5 font-bold text-amber-900">
          <AlertTriangle className="w-4 h-4 mt-0.5 shrink-0" />
          <span className="flex-1 leading-snug">
            {L(
              'تعذر فحص التداخلات الدوائية. راجع المريض يدويًا قبل الصرف.',
              'The interaction check could not run. Review the patient manually before dispensing.'
            )}
          </span>
        </div>
      )}

      {expanded && alerts.length > 0 && (
        <div className="mt-2.5 space-y-1.5">
          {alerts.map((alert, idx) => {
            const st = STYLE_BY_SEVERITY[alert.severity] || STYLE_BY_SEVERITY.info;
            const Icon = st.icon;
            return (
              <div
                key={`${alert.code}-${idx}`}
                className={`rounded-xl border px-3 py-2 flex items-start gap-2 ${st.container}`}
              >
                <Icon className={`w-4 h-4 mt-0.5 shrink-0 ${st.iconColor}`} />
                <div className="min-w-0 flex-1 space-y-0.5">
                  <div className="font-bold leading-snug">{L(alert.title_ar, alert.title_en)}</div>
                  <div className="text-[11px] opacity-90 leading-snug">
                    {L(alert.detail_ar, alert.detail_en)}
                  </div>
                  {onMedicineClick && alert.medicine_ids.length > 0 && (
                    <div className="flex flex-wrap gap-1 pt-1">
                      {alert.medicine_ids.map((mid) => (
                        <button
                          key={mid}
                          type="button"
                          onClick={() => onMedicineClick(mid)}
                          className="px-1.5 py-0.5 rounded-md bg-white/80 hover:bg-white border border-current/20 text-[10px] font-semibold cursor-pointer"
                        >
                          #{mid}
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              </div>
            );
          })}
          {notice && (
            <div className="text-[10px] opacity-75 leading-snug pt-0.5">{L(notice.ar, notice.en)}</div>
          )}
        </div>
      )}
    </div>
  );
};
