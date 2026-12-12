import React, { useCallback, useEffect, useState } from 'react';
import { desktopFailure } from '../lib/desktopErrors';
import {
  Activity,
  AlertTriangle,
  ArrowUpCircle,
  Banknote,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Download,
  FolderOpen,
  HardDrive,
  Monitor,
  Printer,
  RefreshCw,
  RotateCcw,
  Save,
  Search,
  Terminal,
  Wifi,
} from 'lucide-react';
import { useApp } from '@/shared/state/AppContext';
import { formatSize, formatDate, formatNum } from '@/shared/i18n/i18n';
import {
  DesktopBackupEntry,
  DesktopConfig,
  DesktopEngineStatus,
  DesktopLanServer,
  DesktopPrinterCalibration,
  DesktopPrinterInfo,
  DesktopScannerDiagnostics,
  DesktopScannerScanEvent,
  DesktopUpdateInfo,
  DesktopUpdateState,
  getDesktopBridge,
} from '@/shared/lib/desktop';
import { DesktopUpdateCard, updateErrorText } from './DesktopUpdateCard';
import { digitsToAscii, parseMoney } from '@/shared/lib/countInput';

/** The desktop side clamps the left-edge drift correction to this many dots (desktop/src/hardware/calibration.ts). */
const MAX_OFFSET_DOTS = 64;

const STATUS_STYLES: Record<DesktopEngineStatus['state'], { badge: string; ar: string; en: string }> = {
  running: {
    badge: 'bg-emerald-50 text-emerald-700 border-emerald-200',
    ar: 'يعمل بنجاح',
    en: 'Running',
  },
  lan: {
    badge: 'bg-teal-50 text-teal-700 border-teal-200',
    ar: 'متصل بالشبكة (LAN)',
    en: 'LAN Mode',
  },
  starting: {
    badge: 'bg-amber-50 text-amber-700 border-amber-200',
    ar: 'جاري البدء',
    en: 'Starting',
  },
  restarting: {
    badge: 'bg-amber-50 text-amber-700 border-amber-200',
    ar: 'جاري إعادة التشغيل',
    en: 'Restarting',
  },
  stopped: {
    badge: 'bg-slate-100 text-slate-600 border-slate-200',
    ar: 'متوقف',
    en: 'Stopped',
  },
  error: {
    badge: 'bg-rose-50 text-rose-700 border-rose-200',
    ar: 'خطأ في المحرك',
    en: 'Error',
  },
};

export const DesktopControlPanel: React.FC = () => {
  const { lang, notify } = useApp();
  const bridge = getDesktopBridge();
  const ar = lang === 'ar';
  const L = (a: string, e: string) => (ar ? a : e);

  const [cfg, setCfg] = useState<DesktopConfig | null>(null);
  const [status, setStatus] = useState<DesktopEngineStatus | null>(null);
  const [printers, setPrinters] = useState<DesktopPrinterInfo[]>([]);
  // The list is empty both when the machine has no printer and when reading it failed; the panel must
  // say which, or the owner saves a config and prints into nothing.
  const [printersFailed, setPrintersFailed] = useState(false);
  const [offsetClamped, setOffsetClamped] = useState(false);
  const [backups, setBackups] = useState<DesktopBackupEntry[]>([]);

  const [saving, setSaving] = useState(false);
  const [restarting, setRestarting] = useState(false);
  const [refreshingPrinters, setRefreshingPrinters] = useState(false);
  const [testingPrint, setTestingPrint] = useState(false);
  const [openingDrawer, setOpeningDrawer] = useState(false);
  const [calibration, setCalibration] = useState<DesktopPrinterCalibration | null>(null);
  const [savingCalibration, setSavingCalibration] = useState(false);
  const [printingCalibration, setPrintingCalibration] = useState(false);
  const [scannerCapturing, setScannerCapturing] = useState(false);
  const [scannerReading, setScannerReading] = useState<{
    event: DesktopScannerScanEvent;
    diagnostics: DesktopScannerDiagnostics | null;
  } | null>(null);

  const [probingLan, setProbingLan] = useState(false);
  const [lanProbe, setLanProbe] = useState<{ ok: boolean; msg: string } | null>(null);
  const [pingingApi, setPingingApi] = useState(false);
  const [apiPing, setApiPing] = useState<{ ok: boolean; latencyMs?: number } | null>(null);
  const [discoveringLan, setDiscoveringLan] = useState(false);
  const [discoveredServers, setDiscoveredServers] = useState<DesktopLanServer[] | null>(null);

  const [exportingBackup, setExportingBackup] = useState(false);
  const [checkingUpdates, setCheckingUpdates] = useState(false);
  const [updateInfo, setUpdateInfo] = useState<DesktopUpdateInfo | null>(null);
  const [updateState, setUpdateState] = useState<DesktopUpdateState | null>(null);
  const [installingUpdate, setInstallingUpdate] = useState(false);

  const [logsOpen, setLogsOpen] = useState(false);
  const [logTarget, setLogTarget] = useState<'backend' | 'desktop'>('backend');
  const [logLoading, setLogLoading] = useState(false);
  const [logContent, setLogContent] = useState('');
  const [logPath, setLogPath] = useState('');

  useEffect(() => {
    if (!bridge) return;
    let active = true;
    bridge.getConfig().then((c) => { if (active) setCfg(c); }).catch(() => {});
    bridge.getStatus?.().then((s) => { if (active) setStatus(s); }).catch(() => {});
    bridge.listPrinters().then((p) => { if (active) { setPrinters(p); setPrintersFailed(false); } }).catch(() => { if (active) setPrintersFailed(true); });
    bridge.listLocalBackups?.().then((b) => { if (active) setBackups(b); }).catch(() => {});
    bridge.getPrinterCalibration?.().then((c) => { if (active) setCalibration(c); }).catch(() => {});
    bridge.getUpdateState?.().then((st) => { if (active) setUpdateState(st); }).catch(() => {});
    const unsubUpdate = bridge.onUpdateState?.((st) => setUpdateState(st));
    const unsub = bridge.onStatusChange?.((next) => {
      if (active) setStatus(next);
    });
    const unsubScan = bridge.onScannerScan?.((payload) => {
      if (!active) return;
      setScannerReading({ event: payload, diagnostics: null });
      bridge
        .diagnoseScanner?.(payload.samples || [])
        .then((diagnostics) => { if (active) setScannerReading({ event: payload, diagnostics }); })
        .catch(() => {});
    });
    return () => {
      active = false;
      unsub?.();
      unsubScan?.();
      unsubUpdate?.();
    };
  }, [bridge]);

  const fetchLogs = useCallback(
    async (target: 'backend' | 'desktop') => {
      if (!bridge) return;
      setLogLoading(true);
      try {
        const res = await bridge.getLogs(target, 120);
        if (res.ok) {
          setLogContent(res.content);
          setLogPath(res.path);
        } else {
          setLogContent(L('تعذر قراءة ملف السجل.', 'Unable to read log file.'));
          setLogPath(res.path || '');
        }
      } catch (err: any) {
        setLogContent(err?.message || L('تعذر تحميل السجلات', 'Failed to load logs'));
      } finally {
        setLogLoading(false);
      }
    },
    [bridge, ar]
  );

  useEffect(() => {
    if (logsOpen && bridge) {
      fetchLogs(logTarget);
    }
  }, [logsOpen, logTarget, bridge, fetchLogs]);

  if (!bridge) return null;

  const refreshPrinters = async () => {
    setRefreshingPrinters(true);
    try {
      const list = await bridge.listPrinters();
      setPrinters(list);
      setPrintersFailed(false);
      notify(L(`تم تحديث قائمة الطابعات (${formatNum(list.length, lang)})`, `Printers refreshed (${formatNum(list.length, lang)})`), 'info');
    } catch (err: any) {
      setPrintersFailed(true);
      notify(err?.message || L('تعذر تحديث قائمة الطابعات', 'Failed to refresh printers'), 'error');
    } finally {
      setRefreshingPrinters(false);
    }
  };

  const handleSaveConfig = async () => {
    if (!cfg) return;
    setSaving(true);
    try {
      const saved = await bridge.saveConfig(cfg);
      if (!saved.ok || !saved.config) {
        // A refusal comes back as a code: the sentence the operator reads is ours, in their language, and the English
        // line the main process logged stays in the log. Never show that text in a toast.
        console.warn('[desktop] save-config refused:', saved.code, saved.message);
        const copy = desktopFailure(saved.code);
        notify(copy ? L(copy[0], copy[1]) : L('تعذر حفظ إعدادات الديسكتوب', 'Error saving desktop config'), 'error');
        return;
      }
      setCfg(saved.config);
      bridge.getStatus?.().then(setStatus).catch(() => {});
      bridge.getPrinterCalibration?.().then(setCalibration).catch(() => {});
      if (saved.restarted) {
        // A port, database address, mode or backup-folder change restarts the bundled engine. On the counter that is a
        // few seconds where the till cannot sell, so the toast says it rather than a plain "saved".
        notify(
          L(
            'تم حفظ الإعدادات، والمحرك اتعاد تشغيله. الكاشير هيقف ثواني لحد ما يرجع.',
            'Settings saved. The engine restarted, so the till pauses for a few seconds.'
          ),
          'info'
        );
      } else {
        notify(L('تم حفظ إعدادات تطبيق الديسكتوب بنجاح', 'Desktop settings saved'));
      }
    } catch (err: any) {
      notify(err?.message || L('تعذر حفظ إعدادات الديسكتوب', 'Error saving desktop config'), 'error');
    } finally {
      setSaving(false);
    }
  };

  const handleRestartEngine = async () => {
    setRestarting(true);
    try {
      const res = await bridge.restartBackend();
      if (res.ok) {
        notify(L('تم إرسال أمر إعادة تشغيل المحرك', 'Engine restart initiated'), 'info');
        bridge.getStatus?.().then(setStatus).catch(() => {});
      } else {
        notify(res.error || L('تعذر إعادة تشغيل المحرك', 'Failed to restart engine'), 'error');
      }
    } catch (err: any) {
      notify(err?.message || L('تعذر إعادة تشغيل المحرك', 'Failed to restart engine'), 'error');
    } finally {
      setRestarting(false);
    }
  };

  const handlePingActiveApi = async () => {
    const target = status?.apiUrl || cfg?.lanServerUrl;
    if (!target) return;
    setPingingApi(true);
    try {
      const res = await bridge.checkConnection(target);
      setApiPing({ ok: res.ok, latencyMs: res.latencyMs });
    } catch {
      setApiPing({ ok: false });
    } finally {
      setPingingApi(false);
    }
  };

  const handleTestLan = async () => {
    if (!cfg?.lanServerUrl) return;
    setProbingLan(true);
    try {
      const res = await bridge.checkConnection(cfg.lanServerUrl);
      setLanProbe({
        ok: res.ok,
        msg: res.ok
          ? L(`متصل بنجاح (${formatNum(res.latencyMs ?? 0, lang)} مللي ثانية)`, `Connected (${formatNum(res.latencyMs ?? 0, lang)} ms)`)
          : res.detail || L('تعذر الاتصال بالسيرفر', 'Cannot reach server'),
      });
    } catch (err: any) {
      setLanProbe({
        ok: false,
        msg: err?.message || L('تعذر الاتصال بالسيرفر', 'Cannot reach server'),
      });
    } finally {
      setProbingLan(false);
    }
  };

  const handleDiscoverLan = async () => {
    setDiscoveringLan(true);
    try {
      const found = await bridge.discoverLanServers();
      setDiscoveredServers(found);
      if (found.length > 0) {
        notify(
          L(`تم العثور على ${formatNum(found.length, lang)} سيرفر على الشبكة`, `Found ${formatNum(found.length, lang)} server(s) on LAN`),
          'success'
        );
      } else {
        notify(L('لم يتم العثور على سيرفرات فارما كور على الشبكة المحلية', 'No PharmaCore servers found on LAN'), 'info');
      }
    } catch (err: any) {
      notify(err?.message || L('تعذر البحث على الشبكة المحلية', 'LAN discovery failed'), 'error');
      setDiscoveredServers([]);
    } finally {
      setDiscoveringLan(false);
    }
  };

  const handleTestReceipt = async () => {
    if (!cfg) return;
    setTestingPrint(true);
    try {
      const res = await bridge.printTestReceipt({
        deviceName: cfg.printerName || undefined,
        paperWidthMm: cfg.paperWidthMm,
      });
      if (res.ok) {
        notify(L('تم إرسال الإيصال التجريبي للطابعة', 'Test receipt sent to printer'));
      } else {
        notify(res.error || L('تعذرت طباعة الإيصال التجريبي', 'Test receipt print failed'), 'error');
      }
    } catch (err: any) {
      notify(err?.message || L('تعذرت طباعة الإيصال التجريبي', 'Test receipt print failed'), 'error');
    } finally {
      setTestingPrint(false);
    }
  };

  const handleSaveCalibration = async () => {
    if (!bridge || !calibration) return;
    setSavingCalibration(true);
    try {
      const saved = await bridge.savePrinterCalibration(calibration);
      setCalibration(saved);
      notify(L('تم حفظ معايرة الطابعة', 'Printer calibration saved'));
    } catch (err: any) {
      notify(err?.message || L('تعذر حفظ المعايرة', 'Failed to save calibration'), 'error');
    } finally {
      setSavingCalibration(false);
    }
  };

  const handlePrintCalibrationSlip = async () => {
    if (!bridge || !cfg) return;
    setPrintingCalibration(true);
    try {
      const res = await bridge.printCalibrationSlip({
        deviceName: cfg.printerName || undefined,
        paperWidthMm: cfg.paperWidthMm,
      });
      if (res.ok) {
        notify(L('تم إرسال ورقة المعايرة للطابعة', 'Calibration slip sent to the printer'));
      } else {
        // the spooler's English is not a sentence a pharmacist can act on: say what to check, and keep the raw text
        // in the log the panel already collects
        notify(L('الطابعة مش متاحة دلوقتي — اتأكد إنها متوصلة ومشغّلة ومختارة في الإعدادات، وجرّب تاني.', 'The printer is not available right now. Check it is connected, switched on and selected in Settings, then try again.'), 'error');
      }
    } catch (err: any) {
      notify(err?.message || L('تعذر طباعة ورقة المعايرة', 'Failed to print the calibration slip'), 'error');
    } finally {
      setPrintingCalibration(false);
    }
  };

  const handleToggleScannerCapture = async () => {
    if (!bridge) return;
    const next = !scannerCapturing;
    try {
      const res = await bridge.setScannerCapture(next);
      if (res.ok) {
        setScannerCapturing(next);
        notify(
          next
            ? L('بدأ التقاط الباركود — امسح عبوة الآن', 'Scanner capture started — scan a pack now')
            : L('تم إيقاف التقاط الباركود', 'Scanner capture stopped')
        );
      } else {
        notify(res.error || L('تعذر تشغيل التقاط الباركود', 'Failed to start scanner capture'), 'error');
      }
    } catch (err: any) {
      notify(err?.message || L('تعذر تشغيل التقاط الباركود', 'Failed to start scanner capture'), 'error');
    }
  };

  const handleOpenCashDrawer = async () => {
    setOpeningDrawer(true);
    try {
      const res = await bridge.openCashDrawer(cfg?.printerName || undefined);
      if (res.ok) {
        notify(L('تم فتح درج الكاش بنجاح', 'Cash drawer opened'));
      } else {
        notify(res.error || L('تعذر فتح درج الكاش', 'Failed to open cash drawer'), 'error');
      }
    } catch (err: any) {
      notify(err?.message || L('تعذر فتح درج الكاش', 'Failed to open cash drawer'), 'error');
    } finally {
      setOpeningDrawer(false);
    }
  };

  const handleOpenPath = async (target: 'backups' | 'logs' | 'data') => {
    try {
      const res = await bridge.openPath(target);
      if (!res.ok) {
        notify(res.error || L('تعذر فتح المجلد', 'Could not open folder'), 'error');
      }
    } catch (err: any) {
      notify(err?.message || L('تعذر فتح المجلد', 'Could not open folder'), 'error');
    }
  };

  const handleExportBackup = async (filename?: string) => {
    setExportingBackup(true);
    try {
      const res = await bridge.exportBackupToDisk(filename);
      if (res.ok) {
        notify(
          res.savedTo
            ? L(`تم تصدير النسخة الاحتياطية إلى: ${res.savedTo}`, `Backup exported to: ${res.savedTo}`)
            : L('تم تصدير النسخة الاحتياطية بنجاح', 'Backup exported successfully')
        );
      } else if (res.error) {
        notify(res.error, 'error');
      }
    } catch (err: any) {
      notify(err?.message || L('تعذر تصدير النسخة الاحتياطية', 'Backup export failed'), 'error');
    } finally {
      setExportingBackup(false);
    }
  };

  const handleCheckUpdates = async () => {
    setCheckingUpdates(true);
    try {
      if (bridge.checkUpdate) {
        // The installed app checks the release feed itself and can download the update in place.
        const next = await bridge.checkUpdate();
        setUpdateState(next);
        if (next.state === 'error') notify(updateErrorText(next.errorCode, lang) + (next.error ? ` (${next.error})` : ''), 'error');
        else if (next.state === 'available') notify(L(`يتوفر تحديث جديد: v${next.version}`, `Update available: v${next.version}`), 'info');
        else notify(L('تطبيق الديسكتوب محدّث لأحدث إصدار', 'Desktop app is up to date'));
        return;
      }
      const info = await bridge.checkForUpdates();
      setUpdateInfo(info);
      if (info.error) {
        notify(info.error, 'error');
      } else if (info.updateAvailable) {
        notify(
          L(`يتوفر تحديث جديد: v${info.latestVersion}`, `Update available: v${info.latestVersion}`),
          'info'
        );
      } else {
        notify(L('تطبيق الديسكتوب محدّث لأحدث إصدار', 'Desktop app is up to date'));
      }
    } catch (err: any) {
      notify(err?.message || L('تعذر التحقق من التحديثات', 'Update check failed'), 'error');
    } finally {
      setCheckingUpdates(false);
    }
  };

  const handleDownloadUpdate = async () => {
    try {
      setUpdateState(await bridge.downloadUpdate());
    } catch (err: any) {
      notify(err?.message || L('تعذر تنزيل التحديث', 'Update download failed'), 'error');
    }
  };

  const handleInstallUpdate = async () => {
    setInstallingUpdate(true);
    try {
      const res = await bridge.installUpdate();
      if (!res.ok) {
        notify(res.error || L('تعذر تثبيت التحديث', 'Update install failed'), 'error');
        setInstallingUpdate(false);
        return;
      }
      notify(L('التطبيق هيتقفل ويثبت التحديث ثم يفتح تاني', 'The app will restart to finish the update'));
    } catch (err: any) {
      notify(err?.message || L('تعذر تثبيت التحديث', 'Update install failed'), 'error');
      setInstallingUpdate(false);
    }
  };

  // Newer builds report the installer state; older ones only report the release page, so map that
  // report onto the same card instead of keeping two different update UIs around.
  const updateView: DesktopUpdateState | null =
    updateState ??
    (updateInfo
      ? updateInfo.error
        ? { state: 'error', currentVersion: updateInfo.currentVersion, error: updateInfo.error }
        : updateInfo.updateAvailable
          ? {
              state: 'available',
              currentVersion: updateInfo.currentVersion,
              version: updateInfo.latestVersion,
              notes: updateInfo.notes,
            }
          : { state: 'none', currentVersion: updateInfo.currentVersion }
      : null);
  const canInstallUpdate = typeof bridge?.downloadUpdate === 'function' && typeof bridge?.checkUpdate === 'function';
  const savedPrinterMissing = !!cfg?.printerName && !printers.some((p) => p.name === cfg!.printerName);

  const statusMeta = status ? STATUS_STYLES[status.state] : null;
  const versionLabel = status?.version || bridge.appVersion || '2.0.0';

  return (
    <section
      data-testid="desktop-control-panel"
      className="bg-white rounded-2xl border border-slate-200 p-6 space-y-5"
    >
      {/* 1. Live Engine Status Header */}
      <div className="flex flex-wrap items-start justify-between gap-3 pb-4 border-b border-slate-200">
        <div className="space-y-1.5">
          <div className="flex flex-wrap items-center gap-2">
            <Monitor className="w-5 h-5 text-teal-700 shrink-0" />
            <h3 className="font-bold text-slate-900">
              {L('مركز تحكم تطبيق الديسكتوب', 'Desktop Control Center')}
            </h3>
            <span
              dir="ltr"
              className="px-2 py-0.5 rounded-full text-[11px] font-mono font-bold bg-teal-50 text-teal-800 border border-teal-200"
            >
              v{versionLabel}
            </span>
            {statusMeta && (
              <span
                data-testid="desktop-engine-state"
                className={`px-2.5 py-0.5 rounded-full text-[11px] font-bold border ${statusMeta.badge}`}
              >
                {L(statusMeta.ar, statusMeta.en)}
              </span>
            )}
            {apiPing && (
              <span
                data-testid="desktop-api-latency"
                dir="ltr"
                className={`px-2 py-0.5 rounded-full text-[11px] font-mono font-bold border ${
                  !apiPing.ok
                    ? 'bg-rose-50 text-rose-700 border-rose-200'
                    : (apiPing.latencyMs ?? 0) <= 50
                      ? 'bg-emerald-50 text-emerald-700 border-emerald-200'
                      : 'bg-amber-50 text-amber-700 border-amber-200'
                }`}
              >
                {apiPing.ok ? `${formatNum(apiPing.latencyMs ?? 0, lang)} ms` : L('غير متصل', 'Offline')}
              </span>
            )}
          </div>
          {status && (
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[11px] text-slate-500">
              <span>
                {L('رابط الخدمة النشط:', 'Active API:')}{' '}
                <code dir="ltr" className="font-mono font-semibold text-slate-700">
                  {status.apiUrl}
                </code>
              </span>
              {status.mode === 'local' && typeof status.pid === 'number' && (
                <span>
                  {L('معرف العملية (PID):', 'PID:')}{' '}
                  <code dir="ltr" className="font-mono font-semibold text-slate-700">
                    {status.pid}
                  </code>
                </span>
              )}
              {status.restarts > 0 && (
                <span>
                  {L('مرات إعادة التشغيل:', 'Restarts:')}{' '}
                  <strong className="text-slate-700">{formatNum(status.restarts, lang)}</strong>
                </span>
              )}
            </div>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={handlePingActiveApi}
            disabled={pingingApi || !status?.apiUrl}
            className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl border border-slate-200 hover:bg-slate-50 text-xs font-bold text-slate-700 cursor-pointer disabled:opacity-60"
          >
            <Activity className={`w-3.5 h-3.5 text-teal-700 ${pingingApi ? 'animate-pulse' : ''}`} />
            {pingingApi ? L('جاري القياس...', 'Pinging...') : L('قياس الاستجابة', 'Ping API')}
          </button>
          <button
            type="button"
            onClick={handleRestartEngine}
            disabled={restarting}
            className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl border border-slate-200 hover:bg-slate-50 text-xs font-bold text-slate-700 cursor-pointer disabled:opacity-60"
          >
            <RotateCcw className={`w-3.5 h-3.5 text-teal-700 ${restarting ? 'animate-spin' : ''}`} />
            {restarting ? L('جاري إعادة التشغيل...', 'Restarting...') : L('إعادة تشغيل المحرك', 'Restart Engine')}
          </button>
        </div>
      </div>

      {status?.lastError && (
        <div
          role="alert"
          className="flex items-start gap-2 p-3 rounded-xl bg-rose-50 border border-rose-200 text-xs text-rose-700"
        >
          <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
          <div className="min-w-0">
            <div className="font-bold">{L('آخر خطأ بالمحرك المحلي', 'Last Engine Error')}</div>
            <div dir="ltr" className="font-mono text-[11px] break-all mt-0.5">
              {status.lastError}
            </div>
          </div>
        </div>
      )}

      {!cfg ? (
        <p className="text-xs text-slate-500">{L('جاري تحميل إعدادات الديسكتوب...', 'Loading desktop configuration...')}</p>
      ) : (
        <div className="space-y-5 text-xs">
          {/* 2. Deployment Mode & LAN Discovery */}
          <div className="p-4 rounded-2xl bg-slate-50 border border-slate-200/80 space-y-3">
            <div className="flex items-center gap-2 font-bold text-slate-800 text-sm">
              <Wifi className="w-4 h-4 text-teal-700" />
              {L('وضع التشغيل والشبكة المحلية (Local / LAN Multi-POS)', 'Deployment Mode & LAN Multi-POS')}
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <label className="block">
                <span className="font-semibold text-slate-700 block mb-1">
                  {L('وضع التشغيل', 'Deployment Mode')}
                </span>
                <select
                  aria-label={L('وضع التشغيل', 'Deployment Mode')}
                  value={cfg.mode}
                  onChange={(e) => {
                    const nextMode = e.target.value === 'lan' ? 'lan' : 'local';
                    setCfg({ ...cfg, mode: nextMode });
                    setLanProbe(null);
                  }}
                  className="w-full px-3 py-2 rounded-xl border border-slate-200 bg-white"
                >
                  <option value="local">
                    {L('محلي مستقل (SQLite WAL مدمج)', 'Local Standalone (SQLite WAL)')}
                  </option>
                  <option value="lan">
                    {L('شبكة محلية LAN (عدة نقاط بيع + PostgreSQL 16)', 'LAN Multi-POS Client (Central PostgreSQL 16)')}
                  </option>
                </select>
              </label>

              {cfg.mode === 'local' && (
                <label className="block">
                  <span className="font-semibold text-slate-700 block mb-1">
                    {L('منفذ المحرك المحلي (Port)', 'Local Engine Port')}
                  </span>
                  <input
                    type="text"
                    inputMode="numeric"
                    dir="ltr"
                    value={cfg.localPort}
                    onChange={(e) => {
                      // text so an Arabic keyboard works (٣)
                      const raw = digitsToAscii(e.target.value).replace(/[^0-9]/g, '');
                      if (raw !== '') setCfg({ ...cfg, localPort: Number(raw) });
                    }}
                    className="w-full px-3 py-2 rounded-xl border border-slate-200 bg-white font-mono"
                  />
                </label>
              )}
            </div>

            {cfg.mode === 'lan' ? (
              <div className="space-y-3">
                <div className="flex flex-wrap items-end gap-2">
                  <label className="flex-1 min-w-[220px]">
                    <span className="font-semibold text-slate-700 block mb-1">
                      {L('عنوان السيرفر الرئيسي على الشبكة', 'Central LAN Server URL')}
                    </span>
                    <input
                      dir="ltr"
                      value={cfg.lanServerUrl}
                      onChange={(e) => {
                        setCfg({ ...cfg, lanServerUrl: e.target.value });
                        setLanProbe(null);
                      }}
                      placeholder="http://192.168.1.100:8000"
                      className="w-full px-3 py-2 rounded-xl border border-slate-200 bg-white font-mono"
                    />
                  </label>
                  <button
                    type="button"
                    onClick={handleTestLan}
                    disabled={probingLan || !cfg.lanServerUrl.trim()}
                    className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl border border-slate-200 bg-white hover:bg-slate-50 font-bold text-slate-700 cursor-pointer disabled:opacity-60"
                  >
                    <Wifi className="w-3.5 h-3.5 text-teal-700" />
                    {probingLan ? L('جاري الفحص...', 'Testing...') : L('فحص الاتصال', 'Test Connection')}
                  </button>
                  <button
                    type="button"
                    onClick={handleDiscoverLan}
                    disabled={discoveringLan}
                    className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl border border-teal-200 bg-teal-50 hover:bg-slate-100 font-bold text-teal-800 cursor-pointer disabled:opacity-60"
                  >
                    <Search className={`w-3.5 h-3.5 ${discoveringLan ? 'animate-pulse' : ''}`} />
                    {discoveringLan
                      ? L('جاري المسح...', 'Scanning LAN...')
                      : L('اكتشاف سيرفرات الشبكة', 'Auto-Discover LAN Servers')}
                  </button>
                </div>

                {lanProbe && (
                  <div
                    role="status"
                    className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl border font-bold ${
                      lanProbe.ok
                        ? 'bg-emerald-50 border-emerald-200 text-emerald-700'
                        : 'bg-rose-50 border-rose-200 text-rose-700'
                    }`}
                  >
                    {lanProbe.ok ? <CheckCircle2 className="w-3.5 h-3.5" /> : <AlertTriangle className="w-3.5 h-3.5" />}
                    <span>{lanProbe.msg}</span>
                  </div>
                )}

                {discoveredServers !== null && (
                  <div className="space-y-1.5" data-testid="lan-discovered-list">
                    <div className="text-[11px] font-semibold text-slate-600">
                      {discoveredServers.length > 0
                        ? L('السيرفرات المكتشفة على شبكة الصيدلية (اضغط للاختيار):', 'Discovered PharmaCore servers on LAN (click to select):')
                        : L('لم يتم اكتشاف سيرفرات فارما كور نشطة على الشبكة.', 'No active PharmaCore servers discovered on LAN.')}
                    </div>
                    {discoveredServers.length > 0 && (
                      <div className="flex flex-wrap gap-2">
                        {discoveredServers.map((srv) => (
                          <button
                            key={srv.url}
                            type="button"
                            onClick={() => {
                              setCfg({ ...cfg, lanServerUrl: srv.url });
                              setLanProbe({
                                ok: true,
                                msg: L(
                                  `تم اختيار السيرفر (${formatNum(srv.latencyMs, lang)} مللي ثانية)`,
                                  `Server selected (${formatNum(srv.latencyMs, lang)} ms)`
                                ),
                              });
                            }}
                            className={`inline-flex items-center gap-2 px-3 py-2 rounded-xl border text-xs font-bold cursor-pointer transition ${
                              cfg.lanServerUrl === srv.url
                                ? 'border-teal-600 bg-teal-50 text-teal-800'
                                : 'border-slate-200 bg-white text-slate-700 hover:bg-slate-50'
                            }`}
                          >
                            <span dir="ltr" className="font-mono">{srv.url}</span>
                            {srv.system && <span className="text-[10px] text-slate-500">({srv.system})</span>}
                            <span className="px-1.5 py-0.5 rounded-md bg-emerald-50 text-emerald-700 text-[10px]">
                              {formatNum(srv.latencyMs, lang)} ms
                            </span>
                          </button>
                        ))}
                      </div>
                    )}
                  </div>
                )}
              </div>
            ) : (
              <label className="block">
                <span className="font-semibold text-slate-700 block mb-1">
                  {L(
                    'رابط قاعدة بيانات PostgreSQL اختياري (اتركه فارغاً لاستخدام SQLite WAL المحلي)',
                    'Optional PostgreSQL Database URL (leave empty for local SQLite WAL)'
                  )}
                </span>
                <input
                  dir="ltr"
                  value={cfg.databaseUrl}
                  onChange={(e) => setCfg({ ...cfg, databaseUrl: e.target.value })}
                  placeholder="postgresql://pharmacore:pass@127.0.0.1:5432/pharmacore"
                  className="w-full px-3 py-2 rounded-xl border border-slate-200 bg-white font-mono"
                />
              </label>
            )}
          </div>

          {/* 3. Thermal Printer & Cash Drawer Hardware Panel */}
          <div className="p-4 rounded-2xl bg-slate-50 border border-slate-200/80 space-y-3">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2 font-bold text-slate-800 text-sm">
                <Printer className="w-4 h-4 text-teal-700" />
                {L('الطابعة الحرارية ودرج الكاش', 'Thermal Printer & Cash Drawer')}
              </div>
              <button
                type="button"
                onClick={refreshPrinters}
                disabled={refreshingPrinters}
                aria-label={L('تحديث قائمة الطابعات', 'Refresh printers')}
                className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-slate-200 bg-white hover:bg-slate-50 text-[11px] font-bold text-slate-700 cursor-pointer disabled:opacity-60"
              >
                <RefreshCw className={`w-3.5 h-3.5 ${refreshingPrinters ? 'animate-spin' : ''}`} />
                {L('تحديث الطابعات', 'Refresh Printers')}
              </button>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
              <label className="block sm:col-span-2">
                <span className="font-semibold text-slate-700 block mb-1">
                  {L('الطابعة الحرارية', 'Thermal Receipt Printer')}
                </span>
                <select
                  aria-label={L('الطابعة الحرارية', 'Thermal Receipt Printer')}
                  value={cfg.printerName}
                  onChange={(e) => setCfg({ ...cfg, printerName: e.target.value })}
                  className="w-full px-3 py-2 rounded-xl border border-slate-200 bg-white"
                >
                  <option value="">{L('الطابعة الافتراضية للنظام', 'System Default Printer')}</option>
                  {/* A saved printer that this machine no longer has: keep it selectable and named, so the
                      picker never pretends the till is on System Default while the config still points at it. */}
                  {savedPrinterMissing && (
                    <option value={cfg.printerName}>
                      {cfg.printerName} ({L('مش موجودة على الجهاز', 'not found on this machine')})
                    </option>
                  )}
                  {printers.map((p) => (
                    <option key={p.name} value={p.name}>
                      {p.displayName}
                      {p.isDefault ? ' ★' : ''}
                    </option>
                  ))}
                </select>
              </label>

              <label className="block">
                <span className="font-semibold text-slate-700 block mb-1">
                  {L('عرض الورق الحراري', 'Paper Width')}
                </span>
                <select
                  aria-label={L('عرض الورق الحراري', 'Paper Width')}
                  value={String(cfg.paperWidthMm)}
                  onChange={(e) => setCfg({ ...cfg, paperWidthMm: e.target.value === '58' ? 58 : 80 })}
                  className="w-full px-3 py-2 rounded-xl border border-slate-200 bg-white font-mono"
                >
                  <option value="80">{L('80 مم (قياسي)', '80mm (Standard)')}</option>
                  <option value="58">{L('58 مم (مدمج)', '58mm (Compact)')}</option>
                </select>
              </label>
            </div>

            {savedPrinterMissing && !printersFailed && printers.length > 0 && (
              <p data-testid="printer-missing" className="text-[11px] font-semibold text-amber-700">
                {L('الطابعة المحفوظة مش موجودة على الجهاز. اختار طابعة من القائمة، أو وصّل الطابعة وشغّلها وبعدين اضغط تحديث الطابعات.',
                    'The saved printer is not on this machine. Pick one from the list, or connect the printer and refresh.')}
              </p>
            )}

            {printers.length === 0 && (
              <p data-testid="no-printers" className="text-[11px] font-semibold text-amber-700">
                {printersFailed
                  ? L('مقدرناش نقرا قائمة الطابعات من الجهاز. اتأكد إن خدمة الطباعة شغالة وبعدين اضغط تحديث الطابعات.',
                      'The printer list could not be read from this machine. Check the print service, then refresh the list.')
                  : L('مفيش طابعة متعرّفة على الجهاز. وصّل الطابعة وشغّلها وبعدين اضغط تحديث الطابعات.',
                      'No printer found on this machine. Connect and switch the printer on, then refresh the list.')}
              </p>
            )}

            <div className="space-y-2">
              <label className="flex items-center justify-between gap-3 p-3 rounded-xl bg-white border border-slate-200/80 cursor-pointer">
                <span>
                  <span className="font-semibold text-slate-800 block">
                    {L('طباعة صامتة فورية للإيصال بدون نافذة تأكيد', 'Silent instant receipt printing (no print dialog)')}
                  </span>
                  <span className="text-[11px] text-slate-500">
                    {L('يرسل الإيصال الحراري مباشرة للطابعة المحددة بسرعة الكاشير', 'Sends thermal receipts straight to the selected printer')}
                  </span>
                </span>
                <input
                  type="checkbox"
                  className="w-4 h-4 accent-teal-700 shrink-0"
                  checked={cfg.silentPrint}
                  onChange={(e) => setCfg({ ...cfg, silentPrint: e.target.checked })}
                />
              </label>

              <label className="flex items-center justify-between gap-3 p-3 rounded-xl bg-white border border-slate-200/80 cursor-pointer">
                <span>
                  <span className="font-semibold text-slate-800 block">
                    {L('فتح درج الكاش تلقائياً عند البيع النقدي', 'Auto-Open Cash Drawer on Cash Sale')}
                  </span>
                  <span className="text-[11px] text-slate-500">
                    {L('يرسل نبضة ESC/POS لفتح درج النقود فور طباعة فاتورة كاش', 'Sends an ESC/POS drawer kick pulse when printing cash receipts')}
                  </span>
                </span>
                <input
                  type="checkbox"
                  className="w-4 h-4 accent-teal-700 shrink-0"
                  checked={cfg.autoOpenCashDrawer}
                  onChange={(e) => setCfg({ ...cfg, autoOpenCashDrawer: e.target.checked })}
                />
              </label>
            </div>

            <div className="flex flex-wrap items-center gap-2 pt-1">
              <button
                type="button"
                onClick={handleTestReceipt}
                disabled={testingPrint}
                className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl border border-slate-200 bg-white hover:bg-slate-50 font-bold text-slate-700 cursor-pointer disabled:opacity-60"
              >
                <Printer className="w-3.5 h-3.5 text-teal-700" />
                {testingPrint
                  ? L('جاري الطباعة...', 'Printing...')
                  : L('طباعة إيصال تجريبي', 'Print Test Receipt')}
              </button>
              <button
                type="button"
                onClick={handleOpenCashDrawer}
                disabled={openingDrawer}
                className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl border border-slate-200 bg-white hover:bg-slate-50 font-bold text-slate-700 cursor-pointer disabled:opacity-60"
              >
                <Banknote className="w-3.5 h-3.5 text-emerald-700" />
                {openingDrawer
                  ? L('جاري الفتح...', 'Opening...')
                  : L('فتح درج الكاش', 'Open Cash Drawer')}
              </button>
              <button
                type="button"
                onClick={handleSaveConfig}
                disabled={saving}
                className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-teal-700 hover:bg-teal-800 text-white font-bold cursor-pointer disabled:opacity-60 ms-auto"
              >
                <Save className="w-3.5 h-3.5" />
                {saving
                  ? L('جاري الحفظ...', 'Saving...')
                  : L('حفظ إعدادات الديسكتوب', 'Save Desktop Settings')}
              </button>
            </div>
          </div>


          {/* 3b. Printer calibration & scanner diagnostics */}
          <div className="p-4 rounded-2xl bg-slate-50 border border-slate-200/80 space-y-3">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2 font-bold text-slate-800 text-sm">
                <Printer className="w-4 h-4 text-teal-700" />
                {L('معايرة الطابعة والماسح', 'Printer Calibration & Scanner')}
              </div>
              {calibration?.rawMode ? (
                <span className="text-[11px] font-bold px-2 py-1 rounded-lg bg-amber-50 text-amber-700 border border-amber-200">
                  {L('مسار ESC/POS مباشر', 'Raw ESC/POS path')}
                </span>
              ) : null}
            </div>

            <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
              {(
                [
                  ['leftMm', L('الهامش الأيسر (مم)', 'Left margin (mm)')],
                  ['rightMm', L('الهامش الأيمن (مم)', 'Right margin (mm)')],
                  ['topMm', L('الهامش الأعلى (مم)', 'Top margin (mm)')],
                  ['bottomMm', L('الهامش الأسفل (مم)', 'Bottom margin (mm)')],
                ] as const
              ).map(([key, label]) => (
                <label key={key} className="block">
                  <span className="font-semibold text-slate-700 block mb-1">{label}</span>
                  <input
                    type="text"
                    inputMode="decimal"
                    aria-label={label}
                    dir="ltr"
                    value={calibration ? calibration.margins[key] : 0}
                    onChange={(e) => {
                      if (!calibration) return;
                      // text so an Arabic keyboard works (٣)
                      const v = parseMoney(e.target.value);
                      if (v !== null) setCalibration({ ...calibration, margins: { ...calibration.margins, [key]: v } });
                    }}
                    className="w-full px-3 py-2 rounded-xl border border-slate-200 bg-white font-mono"
                  />
                </label>
              ))}
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
              <label className="block">
                <span className="font-semibold text-slate-700 block mb-1">
                  {L('إزاحة أفقية (نقاط)', 'Horizontal offset (dots)')}
                </span>
                <input
                  type="text"
                  inputMode="numeric"
                  aria-label={L('إزاحة أفقية (نقاط)', 'Horizontal offset (dots)')}
                  dir="ltr"
                  value={calibration?.horizontalOffsetDots ?? 0}
                  onChange={(e) => {
                    if (!calibration) return;
                    const raw = digitsToAscii(e.target.value).replace(/[^0-9]/g, '');
                    if (raw === '') return;
                    const typed = Number(raw);
                    setOffsetClamped(typed > MAX_OFFSET_DOTS);
                    setCalibration({ ...calibration, horizontalOffsetDots: Math.min(typed, MAX_OFFSET_DOTS) });
                  }}
                  className="w-full px-3 py-2 rounded-xl border border-slate-200 bg-white font-mono"
                />
                {offsetClamped && (
                  <span data-testid="offset-clamped" className="block mt-1 text-[11px] font-semibold text-amber-700">
                    {L(`أقصى إزاحة ${MAX_OFFSET_DOTS} نقطة. القيمة اتظبطت على ${MAX_OFFSET_DOTS}.`,
                        `The offset goes up to ${MAX_OFFSET_DOTS} dots; the value was set to ${MAX_OFFSET_DOTS}.`)}
                  </span>
                )}
              </label>

              <label className="block">
                <span className="font-semibold text-slate-700 block mb-1">
                  {L('صفحة الحروف العربية', 'Arabic code page')}
                </span>
                <input
                  type="text"
                  inputMode="numeric"
                  aria-label={L('صفحة الحروف العربية', 'Arabic code page')}
                  dir="ltr"
                  value={calibration?.arabicCodePage ?? 31}
                  onChange={(e) => {
                    if (!calibration) return;
                    const raw = digitsToAscii(e.target.value).replace(/[^0-9]/g, '');
                    if (raw !== '') setCalibration({ ...calibration, arabicCodePage: Number(raw) });
                  }}
                  className="w-full px-3 py-2 rounded-xl border border-slate-200 bg-white font-mono"
                />
              </label>

              <label className="flex items-center justify-between gap-3 p-3 rounded-xl bg-white border border-slate-200/80 cursor-pointer">
                <span className="text-[11px] font-semibold text-slate-700">
                  {L('طباعة ESC/POS مباشرة', 'Raw ESC/POS printing')}
                </span>
                <input
                  type="checkbox"
                  aria-label={L('طباعة ESC/POS مباشرة', 'Raw ESC/POS printing')}
                  className="w-4 h-4 accent-teal-700 shrink-0"
                  checked={Boolean(calibration?.rawMode)}
                  onChange={(e) => {
                    if (!calibration) return;
                    setCalibration({ ...calibration, rawMode: e.target.checked });
                  }}
                />
              </label>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={handlePrintCalibrationSlip}
                disabled={printingCalibration}
                className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl border border-slate-200 bg-white hover:bg-slate-50 font-bold text-slate-700 cursor-pointer disabled:opacity-60"
              >
                <Printer className="w-3.5 h-3.5 text-teal-700" />
                {printingCalibration
                  ? L('جاري الطباعة...', 'Printing...')
                  : L('طباعة ورقة المعايرة', 'Print calibration slip')}
              </button>
              <button
                type="button"
                onClick={handleSaveCalibration}
                disabled={savingCalibration || !calibration}
                className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-teal-700 hover:bg-teal-800 text-white font-bold cursor-pointer disabled:opacity-60"
              >
                <Save className="w-3.5 h-3.5" />
                {savingCalibration
                  ? L('جاري الحفظ...', 'Saving...')
                  : L('حفظ المعايرة', 'Save calibration')}
              </button>
              <span className="text-[11px] text-slate-500">
                {L(
                  'اقيس الفراغ يمين ويسار الورقة بعد طباعة الورقة التجريبية وأدخل القيمة هنا',
                  'Measure the blank bands on a printed slip, then enter them here'
                )}
              </span>
            </div>

            <div className="border-t border-slate-200/80 pt-3 space-y-2">
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  onClick={handleToggleScannerCapture}
                  className={`inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl font-bold cursor-pointer ${
                    scannerCapturing
                      ? 'bg-rose-600 hover:bg-rose-700 text-white'
                      : 'border border-slate-200 bg-white hover:bg-slate-50 text-slate-700'
                  }`}
                >
                  {scannerCapturing
                    ? L('إيقاف التقاط الباركود', 'Stop scanner capture')
                    : L('بدء التقاط الباركود', 'Start scanner capture')}
                </button>
                <span className="text-[11px] text-slate-500">
                  {L(
                    'يقرأ باركود GS1 ثنائي الأبعاد حتى لو كان المؤشر خارج خانة البحث',
                    'Captures a GS1 2D scan even when the search field is not focused'
                  )}
                </span>
              </div>

              {scannerReading ? (
                <div className="p-3 rounded-xl bg-white border border-slate-200/80 text-[11px] space-y-1" data-testid="scanner-reading">
                  <div className="font-mono break-all" dir="ltr">{scannerReading.event.raw}</div>
                  <div className="grid grid-cols-2 gap-x-3 gap-y-1">
                    <span>{L('الباركود', 'GTIN')}: <b dir="ltr">{scannerReading.event.scan.gtin || scannerReading.event.scan.ean13 || '—'}</b></span>
                    <span>{L('الصلاحية', 'Expiry')}: <b dir="ltr">{scannerReading.event.scan.expiryDate || '—'}</b></span>
                    <span>{L('التشغيلة', 'Batch')}: <b dir="ltr">{scannerReading.event.scan.batchNumber || '—'}</b></span>
                    <span>{L('السيريال', 'Serial')}: <b dir="ltr">{scannerReading.event.scan.serialNumber || '—'}</b></span>
                  </div>
                  {scannerReading.diagnostics ? (
                    <div className="text-slate-600">{scannerReading.diagnostics.verdict}</div>
                  ) : null}
                  {scannerReading.event.scan.isExpired ? (
                    <div className="flex items-center gap-1 text-rose-700 font-bold">
                      <AlertTriangle className="w-3.5 h-3.5" />
                      {L('العبوة منتهية الصلاحية', 'Pack is expired')}
                    </div>
                  ) : null}
                  {scannerReading.event.scan.warnings.length > 0 ? (
                    <div className="text-amber-700">{scannerReading.event.scan.warnings.join(' · ')}</div>
                  ) : null}
                </div>
              ) : null}
            </div>
          </div>

          {/* 4. Data, Backups, Diagnostics & Updates */}
          <div className="p-4 rounded-2xl bg-slate-50 border border-slate-200/80 space-y-3">
            <div className="flex items-center gap-2 font-bold text-slate-800 text-sm">
              <HardDrive className="w-4 h-4 text-teal-700" />
              {L('البيانات والنسخ الاحتياطي والتشخيص والتحديثات', 'Data, Backups, Diagnostics & Updates')}
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={() => handleOpenPath('backups')}
                className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl border border-slate-200 bg-white hover:bg-slate-50 font-bold text-slate-700 cursor-pointer"
              >
                <FolderOpen className="w-3.5 h-3.5 text-teal-700" />
                {L('مجلد النسخ الاحتياطي', 'Open Backups')}
              </button>
              <button
                type="button"
                onClick={() => handleOpenPath('logs')}
                className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl border border-slate-200 bg-white hover:bg-slate-50 font-bold text-slate-700 cursor-pointer"
              >
                <FolderOpen className="w-3.5 h-3.5 text-slate-500" />
                {L('مجلد السجلات', 'Open Logs')}
              </button>
              <button
                type="button"
                onClick={() => handleOpenPath('data')}
                className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl border border-slate-200 bg-white hover:bg-slate-50 font-bold text-slate-700 cursor-pointer"
              >
                <FolderOpen className="w-3.5 h-3.5 text-slate-500" />
                {L('مجلد البيانات', 'Open Data Folder')}
              </button>
              <button
                type="button"
                onClick={() => handleExportBackup()}
                disabled={exportingBackup}
                className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl border border-teal-200 bg-teal-50 hover:bg-slate-100 font-bold text-teal-800 cursor-pointer disabled:opacity-60"
              >
                <Download className="w-3.5 h-3.5" />
                {exportingBackup
                  ? L('جاري التصدير...', 'Exporting...')
                  : L('تصدير آخر نسخة إلى فلاشة/قرص', 'Export Latest Backup to USB/Drive')}
              </button>
              <button
                type="button"
                onClick={handleCheckUpdates}
                disabled={checkingUpdates}
                className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl border border-slate-200 bg-white hover:bg-slate-50 font-bold text-slate-700 cursor-pointer disabled:opacity-60"
              >
                <ArrowUpCircle className={`w-3.5 h-3.5 text-teal-700 ${checkingUpdates ? 'animate-spin' : ''}`} />
                {checkingUpdates
                  ? L('جاري الفحص...', 'Checking...')
                  : L('التحقق من التحديثات', 'Check for Updates')}
              </button>
            </div>

            {backups.length > 0 && (
              <div className="p-2.5 rounded-xl bg-white border border-slate-200/80 flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-600">
                <div>
                  <span className="font-bold text-slate-800">
                    {L('آخر نسخة محلية:', 'Latest local backup:')}
                  </span>{' '}
                  <code dir="ltr" className="font-mono text-slate-700">{backups[0].name}</code>{' '}
                  <span>({formatSize(backups[0].sizeBytes, lang)})</span>
                  {' • '}
                  <span>{formatDate(backups[0].modifiedAt, lang, true)}</span>
                </div>
                <span className="text-slate-500 font-semibold">
                  {L(
                    `إجمالي ${formatNum(backups.length, lang)} نسخة محفوظة`,
                    `${formatNum(backups.length, lang)} local backups`
                  )}
                </span>
              </div>
            )}

            {updateView && (
              <DesktopUpdateCard
                state={updateView}
                lang={lang}
                busy={checkingUpdates || installingUpdate}
                canInstall={canInstallUpdate}
                releaseUrl={updateInfo?.releaseUrl}
                onCheck={handleCheckUpdates}
                onDownload={handleDownloadUpdate}
                onInstall={handleInstallUpdate}
              />
            )}

            {/* Expandable In-App Live Log Viewer */}
            <div className="rounded-xl border border-slate-200 bg-white overflow-hidden">
              <button
                type="button"
                onClick={() => setLogsOpen((prev) => !prev)}
                aria-expanded={logsOpen}
                className="w-full flex items-center justify-between gap-2 px-3.5 py-2.5 text-xs font-bold text-slate-800 hover:bg-slate-50 cursor-pointer"
              >
                <span className="inline-flex items-center gap-2">
                  <Terminal className="w-4 h-4 text-teal-700" />
                  {L('عارض السجلات المباشر (Live Log Viewer)', 'In-App Live Log Viewer')}
                </span>
                {logsOpen ? <ChevronUp className="w-4 h-4 text-slate-500" /> : <ChevronDown className="w-4 h-4 text-slate-500" />}
              </button>

              {logsOpen && (
                <div className="p-3 border-t border-slate-200 space-y-2.5" data-testid="desktop-log-viewer">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5" role="tablist">
                      <button
                        type="button"
                        role="tab"
                        aria-selected={logTarget === 'backend'}
                        onClick={() => setLogTarget('backend')}
                        className={`px-3 py-1.5 rounded-lg text-[11px] font-mono font-bold cursor-pointer border ${
                          logTarget === 'backend'
                            ? 'bg-teal-700 text-white border-teal-700'
                            : 'bg-slate-50 text-slate-700 border-slate-200 hover:bg-slate-100'
                        }`}
                      >
                        backend.log
                      </button>
                      <button
                        type="button"
                        role="tab"
                        aria-selected={logTarget === 'desktop'}
                        onClick={() => setLogTarget('desktop')}
                        className={`px-3 py-1.5 rounded-lg text-[11px] font-mono font-bold cursor-pointer border ${
                          logTarget === 'desktop'
                            ? 'bg-teal-700 text-white border-teal-700'
                            : 'bg-slate-50 text-slate-700 border-slate-200 hover:bg-slate-100'
                        }`}
                      >
                        desktop.log
                      </button>
                    </div>
                    <button
                      type="button"
                      onClick={() => fetchLogs(logTarget)}
                      disabled={logLoading}
                      className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-slate-200 bg-slate-50 hover:bg-slate-100 text-[11px] font-bold text-slate-700 cursor-pointer disabled:opacity-60"
                    >
                      <RefreshCw className={`w-3 h-3 ${logLoading ? 'animate-spin' : ''}`} />
                      {L('تحديث السجل', 'Refresh Logs')}
                    </button>
                  </div>
                  {logPath && (
                    <div dir="ltr" className="text-[10px] font-mono text-slate-500 truncate">
                      {logPath}
                    </div>
                  )}
                  <pre
                    dir="ltr"
                    className="p-3 rounded-xl bg-slate-950 text-slate-100 font-mono text-[11px] leading-relaxed max-h-60 overflow-auto whitespace-pre-wrap break-words"
                  >
                    {logLoading
                      ? L('جاري قراءة السجل...', 'Loading logs...')
                      : logContent || L('لا توجد سجلات بعد.', 'No log entries yet.')}
                  </pre>
                </div>
              )}
            </div>
          </div>
        </div>
      )}
    </section>
  );
};
