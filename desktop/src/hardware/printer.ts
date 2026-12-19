import { execFile } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import type { BrowserWindow, WebContents } from 'electron';
import { DesktopConfig, DesktopPrinterInfo } from '../shared/types';

/**
 * Standard ESC/POS Cash Drawer Kick pulse (ESC p m t1 t2):
 * 0x1B (ESC), 0x70 ('p'), 0x00 (Pin 2 / drawer 1), 0x19 (25*2ms = 50ms ON), 0xFA (250*2ms = 500ms OFF)
 */
export const ESC_POS_DRAWER_KICK = Buffer.from([0x1b, 0x70, 0x00, 0x19, 0xfa]);

export function buildCashDrawerKickBytes(pin: 0 | 1 = 0): Buffer {
  return Buffer.from([0x1b, 0x70, pin === 1 ? 0x01 : 0x00, 0x19, 0xfa]);
}

export function clampCopies(copies?: number): number {
  const n = Math.floor(Number(copies || 1));
  if (!Number.isFinite(n) || n < 1) return 1;
  return Math.min(10, n);
}

export interface ReceiptMargins {
  /** Unprintable/blank gutter on the left of the slip, in millimetres. */
  leftMm: number;
  rightMm: number;
  topMm: number;
  bottomMm: number;
}

export const DEFAULT_RECEIPT_MARGINS: ReceiptMargins = { leftMm: 0, rightMm: 0, topMm: 0, bottomMm: 0 };

/** A counter slip wider gutter than this is almost always a mis-typed calibration value. */
export const MAX_RECEIPT_MARGIN_MM = 15;

function clampMarginMm(value: unknown, fallback = 0): number {
  const n = Number(value);
  if (!Number.isFinite(n)) return fallback;
  return Math.min(MAX_RECEIPT_MARGIN_MM, Math.max(0, Math.round(n * 10) / 10));
}

export function normalizeMargins(input?: Partial<ReceiptMargins> | null): ReceiptMargins {
  return {
    leftMm: clampMarginMm(input?.leftMm),
    rightMm: clampMarginMm(input?.rightMm),
    topMm: clampMarginMm(input?.topMm),
    bottomMm: clampMarginMm(input?.bottomMm),
  };
}

/** Paper width minus the configured gutters, floored at 20mm so a slip always stays legible. */
export function receiptPrintableWidthMm(paperWidthMm: 80 | 58 = 80, margins?: Partial<ReceiptMargins> | null): number {
  const width = paperWidthMm === 58 ? 58 : 80;
  const normalized = normalizeMargins(margins);
  return Math.max(20, width - normalized.leftMm - normalized.rightMm);
}

export async function listPrinters(
  webContents: WebContents | null | undefined,
  configuredPrinterName = ''
): Promise<DesktopPrinterInfo[]> {
  if (!webContents || webContents.isDestroyed()) {
    return [];
  }
  // Chromium no longer reports which printer is the system default (Electron removed PrinterInfo.isDefault
  // and PrinterInfo.status), so the star marks the printer this app is configured to print to.
  const configured = configuredPrinterName.trim().toLowerCase();
  const printers = await webContents.getPrintersAsync();
  return printers.map((p) => ({
    name: p.name,
    displayName: p.displayName || p.name,
    isDefault: configured !== '' && p.name.trim().toLowerCase() === configured,
  }));
}

export async function printSilent(
  webContents: WebContents | null | undefined,
  options: { deviceName?: string; copies?: number } = {},
  defaultPrinterName = ''
): Promise<{ ok: boolean; error?: string }> {
  if (!webContents || webContents.isDestroyed()) {
    return { ok: false, error: 'Window unavailable' };
  }
  const deviceName = (options.deviceName || defaultPrinterName || '').trim() || undefined;
  const copies = clampCopies(options.copies);

  return new Promise((resolve) => {
    webContents.print(
      {
        silent: true,
        printBackground: true,
        deviceName,
        copies,
        margins: { marginType: 'none' },
      },
      (success, failureReason) => {
        resolve(
          success
            ? { ok: true }
            : { ok: false, error: failureReason || 'Print cancelled or failed' }
        );
      }
    );
  });
}

export function wrapReceiptHtml(
  html: string,
  paperWidthMm: 80 | 58 = 80,
  margins?: Partial<ReceiptMargins> | null
): string {
  const widthMm = paperWidthMm === 58 ? 58 : 80;
  const m = normalizeMargins(margins);
  const contentWidthMm = receiptPrintableWidthMm(widthMm, m);
  const thermalStyle = `<style id="pharmacore-thermal-page">
@page { size: ${widthMm}mm auto; margin: 0; }
html, body {
  margin: 0;
  padding: 0;
  width: ${widthMm}mm;
  background: #ffffff;
  color: #000000;
  font-family: "Cairo", "Segoe UI", Tahoma, Arial, sans-serif;
  -webkit-print-color-adjust: exact;
  print-color-adjust: exact;
}
body {
  padding: ${m.topMm}mm ${m.rightMm}mm ${m.bottomMm}mm ${m.leftMm}mm;
  width: ${contentWidthMm}mm;
}
* { box-sizing: border-box; }
</style>`;

  const trimmed = (html || '').trim();
  if (/<html[\s>]/i.test(trimmed)) {
    if (/<\/head>/i.test(trimmed)) {
      return trimmed.replace(/<\/head>/i, `${thermalStyle}\n</head>`);
    }
    return trimmed.replace(/<html[^>]*>/i, (match) => `${match}<head><meta charset="utf-8" />${thermalStyle}</head>`);
  }

  return `<!doctype html>
<html dir="rtl" lang="ar">
<head>
  <meta charset="utf-8" />
  <title>PharmaCore Receipt</title>
  ${thermalStyle}
</head>
<body>
${trimmed}
</body>
</html>`;
}

export function buildTestReceiptHtml(paperWidthMm: 80 | 58 = 80, appVersion = '2.0.0'): string {
  const widthMm = paperWidthMm === 58 ? 58 : 80;
  const timestamp = new Date().toISOString().replace('T', ' ').slice(0, 19);
  const ruler = widthMm === 58 ? '|-------- 58mm --------|' : '|------------ 80mm ------------|';
  const fontSize = widthMm === 58 ? '11px' : '12px';

  return `<div style="width:${widthMm}mm;padding:3mm 2.5mm;font-size:${fontSize};line-height:1.45;color:#000;">
  <div style="text-align:center;border-bottom:1px dashed #000;padding-bottom:6px;margin-bottom:6px;">
    <div style="font-size:15px;font-weight:800;">PharmaCore ERP</div>
    <div style="font-weight:700;">اختبار الطباعة الحرارية / Thermal Print Test</div>
    <div style="font-size:10px;margin-top:2px;">v${appVersion} · ${widthMm}mm · ${timestamp}</div>
  </div>
  <div style="text-align:center;font-family:Consolas,monospace;font-size:10px;margin:6px 0;">
    ${ruler}
  </div>
  <table style="width:100%;border-collapse:collapse;font-size:${fontSize};margin-bottom:6px;">
    <thead>
      <tr style="border-bottom:1px solid #000;">
        <th style="text-align:right;padding:3px 0;">الصنف / Item</th>
        <th style="text-align:center;padding:3px 0;">الكمية</th>
        <th style="text-align:left;padding:3px 0;">السعر</th>
      </tr>
    </thead>
    <tbody>
      <tr>
        <td style="padding:3px 0;">بنادول إكسترا 24 قرص<br/><span style="font-size:10px;">Panadol Extra 24 Tabs</span></td>
        <td style="text-align:center;">1</td>
        <td style="text-align:left;">45.00</td>
      </tr>
      <tr>
        <td style="padding:3px 0;">أوجمنتين 1 جم<br/><span style="font-size:10px;">Augmentin 1g</span></td>
        <td style="text-align:center;">2</td>
        <td style="text-align:left;">190.00</td>
      </tr>
    </tbody>
  </table>
  <div style="border-top:1px dashed #000;padding-top:5px;display:flex;justify-content:space-between;font-weight:800;">
    <span>الإجمالي / Total</span>
    <span>235.00 EGP</span>
  </div>
  <div style="text-align:center;border-top:1px dashed #000;margin-top:8px;padding-top:6px;font-size:10px;">
    <div>تأكد من وضوح الحروف العربية والإنجليزية والهوامش</div>
    <div>Verify Arabic/English clarity &amp; thermal margins</div>
  </div>
</div>`;
}

const WIN32_RAW_SPOOL_PS = `
$ErrorActionPreference = 'Stop'
$printerName = $env:PHARMACORE_PRINTER_NAME
$b64 = $env:PHARMACORE_RAW_BYTES_B64
$docName = $env:PHARMACORE_DOC_NAME
if ([string]::IsNullOrWhiteSpace($docName)) { $docName = 'PharmaCore Raw Print' }
if ([string]::IsNullOrWhiteSpace($b64)) { throw 'Missing raw ESC/POS payload' }
if ([string]::IsNullOrWhiteSpace($printerName)) {
  Add-Type -AssemblyName System.Drawing
  $ps = New-Object System.Drawing.Printing.PrinterSettings
  $printerName = $ps.PrinterName
}
if ([string]::IsNullOrWhiteSpace($printerName)) {
  throw 'No printer configured or default Windows printer available'
}
$bytes = [Convert]::FromBase64String($b64)
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;

public class PharmaCoreRawSpooler {
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    public class DOCINFOA {
        [MarshalAs(UnmanagedType.LPWStr)] public string pDocName;
        [MarshalAs(UnmanagedType.LPWStr)] public string pOutputFile;
        [MarshalAs(UnmanagedType.LPWStr)] public string pDataType;
    }

    [DllImport("winspool.drv", EntryPoint = "OpenPrinterW", SetLastError = true, CharSet = CharSet.Unicode)]
    public static extern bool OpenPrinter(string src, out IntPtr hPrinter, IntPtr pd);

    [DllImport("winspool.drv", SetLastError = true)]
    public static extern bool ClosePrinter(IntPtr hPrinter);

    [DllImport("winspool.drv", EntryPoint = "StartDocPrinterW", SetLastError = true, CharSet = CharSet.Unicode)]
    public static extern bool StartDocPrinter(IntPtr hPrinter, int level, [In] DOCINFOA di);

    [DllImport("winspool.drv", SetLastError = true)]
    public static extern bool EndDocPrinter(IntPtr hPrinter);

    [DllImport("winspool.drv", SetLastError = true)]
    public static extern bool StartPagePrinter(IntPtr hPrinter);

    [DllImport("winspool.drv", SetLastError = true)]
    public static extern bool EndPagePrinter(IntPtr hPrinter);

    [DllImport("winspool.drv", SetLastError = true)]
    public static extern bool WritePrinter(IntPtr hPrinter, byte[] pBytes, int dwCount, out int dwWritten);

    public static void SendRaw(string printerName, byte[] data, string docName) {
        IntPtr hPrinter = IntPtr.Zero;
        if (!OpenPrinter(printerName, out hPrinter, IntPtr.Zero)) {
            throw new Exception("OpenPrinter failed (" + Marshal.GetLastWin32Error() + ") for " + printerName);
        }
        try {
            var di = new DOCINFOA { pDocName = string.IsNullOrWhiteSpace(docName) ? "PharmaCore Raw Print" : docName, pDataType = "RAW" };
            if (!StartDocPrinter(hPrinter, 1, di)) {
                throw new Exception("StartDocPrinter failed (" + Marshal.GetLastWin32Error() + ")");
            }
            try {
                if (!StartPagePrinter(hPrinter)) {
                    throw new Exception("StartPagePrinter failed (" + Marshal.GetLastWin32Error() + ")");
                }
                int written = 0;
                if (!WritePrinter(hPrinter, data, data.Length, out written)) {
                    throw new Exception("WritePrinter failed (" + Marshal.GetLastWin32Error() + ")");
                }
                EndPagePrinter(hPrinter);
            } finally {
                EndDocPrinter(hPrinter);
            }
        } finally {
            ClosePrinter(hPrinter);
        }
    }
}
"@
[PharmaCoreRawSpooler]::SendRaw($printerName, $bytes, $docName)
`;

export interface RawPrintDeps {
  platform?: NodeJS.Platform;
  execFileFn?: typeof execFile;
  /** Unix only: writes the byte payload to this path instead of a temp file (tests). */
  tempDir?: string;
}

export interface RawPrintOptions {
  deviceName?: string;
  copies?: number;
  /** Spooler document name shown in the Windows print queue. */
  documentName?: string;
}

const MAX_RAW_COPIES = 10;

/**
 * Send a raw byte payload to a Windows printer queue through the spooler's RAW
 * datatype. This is the only way to deliver ESC/POS control bytes (cut, drawer
 * kick, code page) without a printer driver interpreting them as text.
 */
function spoolWindowsRaw(
  bytes: Buffer,
  options: RawPrintOptions,
  execFn: typeof execFile
): Promise<{ ok: boolean; error?: string }> {
  const encodedCommand = Buffer.from(WIN32_RAW_SPOOL_PS, 'utf16le').toString('base64');

  return new Promise((resolve) => {
    execFn(
      'powershell.exe',
      ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-EncodedCommand', encodedCommand],
      {
        timeout: 8000,
        windowsHide: true,
        env: {
          ...process.env,
          PHARMACORE_PRINTER_NAME: (options.deviceName || '').trim(),
          PHARMACORE_RAW_BYTES_B64: bytes.toString('base64'),
          PHARMACORE_DOC_NAME: (options.documentName || '').trim(),
        },
      },
      (err, _stdout, stderr) => {
        if (err) {
          const detail = (stderr || err.message || 'Raw print failed').trim();
          resolve({ ok: false, error: detail });
          return;
        }
        resolve({ ok: true });
      }
    );
  });
}

function spoolUnixRaw(
  bytes: Buffer,
  options: RawPrintOptions,
  execFn: typeof execFile,
  tempDir?: string
): Promise<{ ok: boolean; error?: string }> {
  const dir = tempDir || os.tmpdir();
  const filePath = path.join(dir, `pharmacore-raw-${process.pid}-${Date.now()}.bin`);
  try {
    fs.writeFileSync(filePath, bytes);
  } catch (err: unknown) {
    return Promise.resolve({ ok: false, error: err instanceof Error ? err.message : String(err) });
  }

  const args = ['-o', 'raw'];
  const printer = (options.deviceName || '').trim();
  if (printer) args.push('-d', printer);
  args.push(filePath);

  return new Promise((resolve) => {
    execFn('lp', args, { timeout: 15000 }, (err, _stdout, stderr) => {
      try {
        fs.unlinkSync(filePath);
      } catch {
        // temp cleanup is best effort
      }
      if (err) {
        resolve({ ok: false, error: (stderr || err.message || 'lp failed').trim() });
        return;
      }
      resolve({ ok: true });
    });
  });
}

/**
 * Print a raw ESC/POS byte stream. Windows goes through the spooler RAW datatype,
 * Linux/macOS through `lp -o raw`. Copies are capped, and the payload is never
 * reinterpreted as text on the way to the device.
 */
export async function printRawEscPos(
  bytes: Buffer,
  options: RawPrintOptions = {},
  deps: RawPrintDeps = {}
): Promise<{ ok: boolean; error?: string }> {
  if (!bytes || bytes.length === 0) {
    return { ok: false, error: 'Empty ESC/POS payload' };
  }

  const platform = deps.platform ?? process.platform;
  const execFn = deps.execFileFn ?? execFile;
  const copies = clampCopies(options.copies);
  const cappedCopies = Math.min(MAX_RAW_COPIES, copies);

  for (let copy = 0; copy < cappedCopies; copy += 1) {
    const result =
      platform === 'win32'
        ? await spoolWindowsRaw(bytes, options, execFn)
        : await spoolUnixRaw(bytes, options, execFn, deps.tempDir);
    if (!result.ok) return result;
  }

  return { ok: true };
}

export interface CashDrawerDeps {
  platform?: NodeJS.Platform;
  execFileFn?: typeof execFile;
}

export async function openCashDrawer(
  printerName?: string,
  deps: CashDrawerDeps = {}
): Promise<{ ok: boolean; error?: string }> {
  const platform = deps.platform ?? process.platform;
  if (platform !== 'win32') {
    return {
      ok: false,
      error: `Cash drawer Win32 spooler kick is only supported on Windows (current: ${platform})`,
    };
  }

  return printRawEscPos(
    buildCashDrawerKickBytes(0),
    { deviceName: (printerName || '').trim(), documentName: 'PharmaCore Cash Drawer' },
    { platform, execFileFn: deps.execFileFn }
  );
}

export interface PrintReceiptOptions {
  deviceName?: string;
  copies?: number;
  paperWidthMm?: 80 | 58;
  openDrawer?: boolean;
  /** Calibrated gutters for this printer (see ./calibration). */
  margins?: Partial<ReceiptMargins>;
}

export interface PrintReceiptResult {
  ok: boolean;
  error?: string;
  /** The drawer kick the receipt asked for, when it asked for one: a receipt that printed while the drawer stayed
   *  shut is a cash sale the cashier has to finish by hand, and the till has to be able to say so. */
  drawer?: { ok: boolean; error?: string };
}

export interface PrintReceiptDeps {
  BrowserWindowCtor?: typeof BrowserWindow;
  openCashDrawerFn?: (printerName?: string) => Promise<{ ok: boolean; error?: string }>;
}

export async function printReceiptHtml(
  html: string,
  options: PrintReceiptOptions = {},
  config?: Pick<DesktopConfig, 'printerName' | 'paperWidthMm' | 'autoOpenCashDrawer'>,
  deps: PrintReceiptDeps = {}
): Promise<PrintReceiptResult> {
  if (!html || !html.trim()) {
    return { ok: false, error: 'Empty receipt HTML' };
  }

  const widthMm: 80 | 58 =
    options.paperWidthMm === 58
      ? 58
      : options.paperWidthMm === 80
        ? 80
        : config?.paperWidthMm === 58
          ? 58
          : 80;
  const deviceName = (options.deviceName || config?.printerName || '').trim() || undefined;
  const copies = clampCopies(options.copies);
  const shouldOpenDrawer =
    options.openDrawer !== undefined ? options.openDrawer : Boolean(config?.autoOpenCashDrawer);

  const wrapped = wrapReceiptHtml(html, widthMm, options.margins);
  const BrowserWindowCtor =
    deps.BrowserWindowCtor ?? (require('electron') as typeof import('electron')).BrowserWindow;

  const hiddenWindow = new BrowserWindowCtor({
    show: false,
    width: widthMm === 58 ? 240 : 320,
    height: 640,
    webPreferences: {
      sandbox: true,
      contextIsolation: true,
      nodeIntegration: false,
    },
  });

  let tmpHtmlFile: string | null = null;

  try {
    const loadDone = new Promise<void>((resolve, reject) => {
      hiddenWindow.webContents.once('did-finish-load', () => resolve());
      hiddenWindow.webContents.once('did-fail-load', (_e, _code, desc) => {
        reject(new Error(`Failed to render receipt HTML: ${desc}`));
      });
    });

    if (Buffer.byteLength(wrapped, 'utf-8') > 200_000) {
      tmpHtmlFile = path.join(os.tmpdir(), `pharmacore-receipt-${process.pid}-${Date.now()}.html`);
      fs.writeFileSync(tmpHtmlFile, wrapped, 'utf-8');
      await hiddenWindow.loadFile(tmpHtmlFile);
    } else {
      await hiddenWindow.loadURL(`data:text/html;charset=utf-8,${encodeURIComponent(wrapped)}`);
    }

    await loadDone;

    const printResult = await new Promise<{ ok: boolean; error?: string }>((resolve) => {
      hiddenWindow.webContents.print(
        {
          silent: true,
          printBackground: true,
          deviceName,
          copies,
          pageSize: {
            width: widthMm * 1000,
            height: 297000,
          },
          margins: { marginType: 'none' },
        },
        (success, failureReason) => {
          resolve(
            success
              ? { ok: true }
              : { ok: false, error: failureReason || 'Thermal receipt print failed' }
          );
        }
      );
    });

    if (!printResult.ok || !shouldOpenDrawer) return printResult;

    const kickFn = deps.openCashDrawerFn ?? openCashDrawer;
    const drawer = await kickFn(deviceName).catch((err: unknown) => ({
      ok: false,
      error: err instanceof Error ? err.message : String(err),
    }));
    return { ...printResult, drawer };
  } catch (err: unknown) {
    const msg = err instanceof Error ? err.message : String(err);
    return { ok: false, error: msg };
  } finally {
    if (!hiddenWindow.isDestroyed()) {
      hiddenWindow.destroy();
    }
    if (tmpHtmlFile) {
      try {
        fs.unlinkSync(tmpHtmlFile);
      } catch {
        // ignore temp cleanup failure
      }
    }
  }
}
