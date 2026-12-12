import { EventEmitter } from 'node:events';
import type { BrowserWindow } from 'electron';
import { describe, expect, it } from 'vitest';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import {
  buildCashDrawerKickBytes,
  buildTestReceiptHtml,
  listPrinters,
  ESC_POS_DRAWER_KICK,
  normalizeMargins,
  openCashDrawer,
  printRawEscPos,
  printReceiptHtml,
  receiptPrintableWidthMm,
  wrapReceiptHtml,
} from '../src/hardware/printer';

describe('Commercial pharmacy thermal printing & cash drawer engine', () => {
  it('builds exact ESC/POS cash drawer kick bytes [0x1B, 0x70, 0x00, 0x19, 0xFA]', () => {
    expect(Array.from(ESC_POS_DRAWER_KICK)).toEqual([0x1b, 0x70, 0x00, 0x19, 0xfa]);
    expect(Array.from(buildCashDrawerKickBytes(0))).toEqual([0x1b, 0x70, 0x00, 0x19, 0xfa]);
    expect(Array.from(buildCashDrawerKickBytes(1))).toEqual([0x1b, 0x70, 0x01, 0x19, 0xfa]);
  });

  it('wraps receipt HTML fragments and full documents with exact 80mm / 58mm @page thermal rules', () => {
    const wrapped80 = wrapReceiptHtml('<div>Receipt</div>', 80);
    expect(wrapped80).toContain('@page { size: 80mm auto; margin: 0; }');
    expect(wrapped80).toContain('width: 80mm;');

    const wrapped58 = wrapReceiptHtml('<!doctype html><html><head></head><body>Hi</body></html>', 58);
    expect(wrapped58).toContain('@page { size: 58mm auto; margin: 0; }');
    expect(wrapped58).toContain('width: 58mm;');
  });

  it('builds bilingual Arabic/English test receipt HTML for both 80mm and 58mm widths', () => {
    const html80 = buildTestReceiptHtml(80, '2.0.0');
    expect(html80).toContain('PharmaCore ERP');
    expect(html80).toContain('اختبار الطباعة الحرارية');
    expect(html80).toContain('Thermal Print Test');
    expect(html80).toContain('80mm');
    expect(html80).toContain('v2.0.0');

    const html58 = buildTestReceiptHtml(58, '2.0.0');
    expect(html58).toContain('58mm');
  });

  it('handles cash drawer kick gracefully across platforms and passes raw base64 ESC/POS payload on Windows', async () => {
    const linuxRes = await openCashDrawer('Thermal-80', { platform: 'linux' });
    expect(linuxRes.ok).toBe(false);
    expect(linuxRes.error).toContain('Windows');

    let capturedEnv: NodeJS.ProcessEnv | undefined;
    const winOk = await openCashDrawer('XP-80C', {
      platform: 'win32',
      execFileFn: ((_file: string, _args: string[], opts: { env?: NodeJS.ProcessEnv }, cb: (err: Error | null, stdout: string, stderr: string) => void) => {
        capturedEnv = opts.env;
        cb(null, '', '');
      }) as unknown as typeof import('node:child_process').execFile,
    });

    expect(winOk).toEqual({ ok: true });
    expect(capturedEnv?.PHARMACORE_PRINTER_NAME).toBe('XP-80C');
    expect(Buffer.from(capturedEnv?.PHARMACORE_RAW_BYTES_B64 || '', 'base64')).toEqual(ESC_POS_DRAWER_KICK);

    const winErr = await openCashDrawer('MissingPrinter', {
      platform: 'win32',
      execFileFn: ((_file: string, _args: string[], _opts: unknown, cb: (err: Error | null, stdout: string, stderr: string) => void) => {
        cb(new Error('Spooler failed'), '', 'OpenPrinter failed (1801)');
      }) as unknown as typeof import('node:child_process').execFile,
    });
    expect(winErr.ok).toBe(false);
    expect(winErr.error).toContain('OpenPrinter failed');
  });

  it('prints receipt HTML via hidden off-screen BrowserWindow with micron pageSize, cleans up, and kicks cash drawer', async () => {
    let createdOpts: Record<string, unknown> | undefined;
    let printOpts: Record<string, unknown> | undefined;
    let destroyed = false;
    let drawerKickedFor: string | undefined;

    class FakeBrowserWindow {
      public webContents = Object.assign(new EventEmitter(), {
        print: (opts: Record<string, unknown>, cb: (ok: boolean, reason: string) => void) => {
          printOpts = opts;
          cb(true, '');
        },
      });

      constructor(opts: Record<string, unknown>) {
        createdOpts = opts;
      }

      async loadURL(_url: string): Promise<void> {
        setImmediate(() => this.webContents.emit('did-finish-load'));
      }

      isDestroyed(): boolean {
        return destroyed;
      }

      destroy(): void {
        destroyed = true;
      }
    }

    const res = await printReceiptHtml(
      '<div>Sale #1001</div>',
      { deviceName: 'XP-58', paperWidthMm: 58, copies: 2, openDrawer: true },
      { printerName: 'DefaultPrinter', paperWidthMm: 80, autoOpenCashDrawer: false },
      {
        BrowserWindowCtor: FakeBrowserWindow as unknown as typeof BrowserWindow,
        openCashDrawerFn: async (printer) => {
          drawerKickedFor = printer;
          return { ok: true };
        },
      }
    );

    expect(res).toEqual({ ok: true, drawer: { ok: true } });
    expect(createdOpts?.show).toBe(false);
    expect(printOpts).toMatchObject({
      silent: true,
      deviceName: 'XP-58',
      copies: 2,
      pageSize: { width: 58000, height: 297000 },
      margins: { marginType: 'none' },
    });
    expect(destroyed).toBe(true);
    expect(drawerKickedFor).toBe('XP-58');
  });

  it('reports a drawer that did not open, while the receipt itself is still a success', async () => {
    class FakeBrowserWindow {
      public webContents = Object.assign(new EventEmitter(), {
        print: (_opts: Record<string, unknown>, cb: (ok: boolean, reason: string) => void) => cb(true, ''),
      });
      async loadURL(): Promise<void> {
        setImmediate(() => this.webContents.emit('did-finish-load'));
      }
      isDestroyed(): boolean { return false; }
      destroy(): void {}
    }

    const res = await printReceiptHtml(
      '<div>Sale #1002</div>',
      { deviceName: 'XP-80C', paperWidthMm: 80, openDrawer: true },
      { printerName: 'XP-80C', paperWidthMm: 80, autoOpenCashDrawer: true },
      {
        BrowserWindowCtor: FakeBrowserWindow as unknown as typeof BrowserWindow,
        openCashDrawerFn: async () => ({ ok: false, error: 'OpenPrinter failed (1801) for XP-80C' }),
      }
    );

    // the paper is out, so the print is not a failure - but the cash sale's drawer is, and the till has to say so
    expect(res.ok).toBe(true);
    expect(res.drawer).toEqual({ ok: false, error: 'OpenPrinter failed (1801) for XP-80C' });
  });

  it('does not kick the drawer when the receipt did not print', async () => {
    let kicked = false;
    class FailingWindow {
      public webContents = Object.assign(new EventEmitter(), {
        print: (_opts: Record<string, unknown>, cb: (ok: boolean, reason: string) => void) => cb(false, 'cancelled'),
      });
      async loadURL(): Promise<void> {
        setImmediate(() => this.webContents.emit('did-finish-load'));
      }
      isDestroyed(): boolean { return false; }
      destroy(): void {}
    }

    const res = await printReceiptHtml(
      '<div>Sale #1003</div>',
      { deviceName: 'XP-80C', openDrawer: true },
      { printerName: 'XP-80C', paperWidthMm: 80, autoOpenCashDrawer: true },
      {
        BrowserWindowCtor: FailingWindow as unknown as typeof BrowserWindow,
        openCashDrawerFn: async () => { kicked = true; return { ok: true }; },
      }
    );

    expect(res).toEqual({ ok: false, error: 'cancelled' });
    expect(kicked).toBe(false);
  });
});

describe('Receipt margin calibration and raw ESC/POS transport', () => {
  it('applies calibrated gutters to the thermal page and keeps the content width inside the paper', () => {
    const html = wrapReceiptHtml('<div>Receipt</div>', 80, {
      leftMm: 2,
      rightMm: 3,
      topMm: 1.5,
      bottomMm: 4,
    });

    expect(html).toContain('padding: 1.5mm 3mm 4mm 2mm;');
    expect(html).toContain('width: 75mm;');
    expect(html).toContain('@page { size: 80mm auto; margin: 0; }');
  });

  it('clamps margins to the supported range and never lets a slip collapse below 20mm', () => {
    expect(normalizeMargins({ leftMm: -5, rightMm: 99, topMm: 2.46, bottomMm: Number.NaN })).toEqual({
      leftMm: 0,
      rightMm: 15,
      topMm: 2.5,
      bottomMm: 0,
    });

    expect(receiptPrintableWidthMm(80, { leftMm: 15, rightMm: 15 })).toBe(50);
    expect(receiptPrintableWidthMm(58, { leftMm: 15, rightMm: 15 })).toBe(28);
    expect(receiptPrintableWidthMm(58, { leftMm: 15, rightMm: 15, topMm: 0, bottomMm: 0 })).toBeGreaterThanOrEqual(20);
  });

  it('renders the receipt HTML with the calibrated margins when printing', async () => {
    let loadedUrl = '';

    class FakeBrowserWindow {
      public webContents = Object.assign(new EventEmitter(), {
        print: (_opts: Record<string, unknown>, cb: (ok: boolean, reason: string) => void) => cb(true, ''),
      });

      constructor(_opts: Record<string, unknown>) {}

      async loadURL(url: string): Promise<void> {
        loadedUrl = url;
        setImmediate(() => this.webContents.emit('did-finish-load'));
      }

      isDestroyed(): boolean {
        return false;
      }

      destroy(): void {}
    }

    const res = await printReceiptHtml(
      '<div>Sale</div>',
      { paperWidthMm: 58, margins: { leftMm: 2, rightMm: 2 } },
      { printerName: 'XP-58', paperWidthMm: 58, autoOpenCashDrawer: false },
      { BrowserWindowCtor: FakeBrowserWindow as unknown as typeof BrowserWindow }
    );

    expect(res).toEqual({ ok: true });
    const decoded = decodeURIComponent(loadedUrl.replace('data:text/html;charset=utf-8,', ''));
    expect(decoded).toContain('padding: 0mm 2mm 0mm 2mm;');
    expect(decoded).toContain('width: 54mm;');
  });

  it('spools raw ESC/POS bytes through the Windows spooler with the document name', async () => {
    const payload = Buffer.from([0x1b, 0x40, 0x41, 0x0a]);
    let capturedEnv: NodeJS.ProcessEnv | undefined;
    let invocations = 0;

    const res = await printRawEscPos(
      payload,
      { deviceName: 'XP-80C', documentName: 'PharmaCore Calibration', copies: 2 },
      {
        platform: 'win32',
        execFileFn: ((_file: string, _args: string[], opts: { env?: NodeJS.ProcessEnv }, cb: (e: Error | null, out: string, err: string) => void) => {
          invocations += 1;
          capturedEnv = opts.env;
          cb(null, '', '');
        }) as unknown as typeof import('node:child_process').execFile,
      }
    );

    expect(res).toEqual({ ok: true });
    expect(invocations).toBe(2);
    expect(capturedEnv?.PHARMACORE_PRINTER_NAME).toBe('XP-80C');
    expect(capturedEnv?.PHARMACORE_DOC_NAME).toBe('PharmaCore Calibration');
    expect(Buffer.from(capturedEnv?.PHARMACORE_RAW_BYTES_B64 || '', 'base64')).toEqual(payload);
  });

  it('spools raw bytes to a Unix queue with lp -o raw and cleans up the temp file', async () => {
    const payload = Buffer.from([0x1b, 0x40, 0x42, 0x0a]);
    const tempDir = fs.mkdtempSync(path.join(os.tmpdir(), 'pharmacore-raw-'));
    let capturedArgs: string[] = [];
    let fileBytes: Buffer | null = null;
    let filePathSeen = '';

    const res = await printRawEscPos(
      payload,
      { deviceName: 'XP-58' },
      {
        platform: 'linux',
        tempDir,
        execFileFn: ((file: string, args: string[], _opts: unknown, cb: (e: Error | null, out: string, err: string) => void) => {
          expect(file).toBe('lp');
          capturedArgs = args;
          filePathSeen = args[args.length - 1];
          fileBytes = fs.readFileSync(filePathSeen);
          cb(null, 'request id is XP-58-42', '');
        }) as unknown as typeof import('node:child_process').execFile,
      }
    );

    expect(res).toEqual({ ok: true });
    expect(capturedArgs.slice(0, 3)).toEqual(['-o', 'raw', '-d']);
    expect(capturedArgs[3]).toBe('XP-58');
    expect(fileBytes).toEqual(payload);
    expect(fs.existsSync(filePathSeen)).toBe(false);
    expect(fs.readdirSync(tempDir)).toEqual([]);
    fs.rmSync(tempDir, { recursive: true, force: true });
  });

  it('rejects an empty raw payload and caps copies at ten', async () => {
    const empty = await printRawEscPos(Buffer.alloc(0), {}, { platform: 'win32' });
    expect(empty.ok).toBe(false);
    expect(empty.error).toContain('Empty ESC/POS payload');

    let invocations = 0;
    await printRawEscPos(
      Buffer.from([0x1b, 0x40]),
      { copies: 50 },
      {
        platform: 'win32',
        execFileFn: ((_f: string, _a: string[], _o: unknown, cb: (e: Error | null, out: string, err: string) => void) => {
          invocations += 1;
          cb(null, '', '');
        }) as unknown as typeof import('node:child_process').execFile,
      }
    );
    expect(invocations).toBe(10);
  });
});

describe('listPrinters on a Chromium that no longer reports a default printer', () => {
  const fakeWindow = (names: string[]) =>
    ({
      isDestroyed: () => false,
      getPrintersAsync: async () => names.map((name) => ({ name, displayName: `${name} (copy)` })),
    }) as unknown as BrowserWindow['webContents'];

  it('marks the printer the app is configured to print to', async () => {
    const list = await listPrinters(fakeWindow(['EPSON TM-T20III', 'Microsoft Print to PDF']), 'epson tm-t20iii');
    expect(list).toEqual([
      { name: 'EPSON TM-T20III', displayName: 'EPSON TM-T20III (copy)', isDefault: true },
      { name: 'Microsoft Print to PDF', displayName: 'Microsoft Print to PDF (copy)', isDefault: false },
    ]);
  });

  it('marks nothing when no printer is configured yet', async () => {
    const list = await listPrinters(fakeWindow(['EPSON TM-T20III']), '');
    expect(list[0].isDefault).toBe(false);
  });

  it('reports no status, because Chromium stopped providing one', async () => {
    const list = await listPrinters(fakeWindow(['EPSON TM-T20III']), 'EPSON TM-T20III');
    expect('status' in list[0]).toBe(false);
  });

  it('returns nothing for a destroyed window', async () => {
    const dead = { isDestroyed: () => true } as unknown as BrowserWindow['webContents'];
    expect(await listPrinters(dead, 'x')).toEqual([]);
  });
});
