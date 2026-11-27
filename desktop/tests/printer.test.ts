import { EventEmitter } from 'node:events';
import type { BrowserWindow } from 'electron';
import { describe, expect, it } from 'vitest';
import {
  buildCashDrawerKickBytes,
  buildTestReceiptHtml,
  ESC_POS_DRAWER_KICK,
  openCashDrawer,
  printReceiptHtml,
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

    expect(res).toEqual({ ok: true });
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
});
