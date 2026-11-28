import fs from 'node:fs';
import path from 'node:path';

export interface RotatingLoggerOptions {
  filePath: string;
  maxBytes?: number;
  maxArchives?: number;
}

const DEFAULT_MAX_BYTES = 5 * 1024 * 1024; // 5 MB
const DEFAULT_MAX_ARCHIVES = 3;

export class RotatingFileLogger {
  public readonly filePath: string;
  private readonly maxBytes: number;
  private readonly maxArchives: number;
  private currentSize: number;

  constructor(options: RotatingLoggerOptions) {
    this.filePath = options.filePath;
    this.maxBytes = Math.max(64, options.maxBytes ?? DEFAULT_MAX_BYTES);
    this.maxArchives = Math.max(1, options.maxArchives ?? DEFAULT_MAX_ARCHIVES);
    fs.mkdirSync(path.dirname(this.filePath), { recursive: true });
    this.currentSize = this.measureExistingSize();
  }

  private measureExistingSize(): number {
    try {
      return fs.statSync(this.filePath).size;
    } catch {
      return 0;
    }
  }

  private rotate(): void {
    try {
      const oldest = `${this.filePath}.${this.maxArchives}`;
      if (fs.existsSync(oldest)) {
        fs.unlinkSync(oldest);
      }

      for (let i = this.maxArchives - 1; i >= 1; i--) {
        const src = `${this.filePath}.${i}`;
        const dst = `${this.filePath}.${i + 1}`;
        if (fs.existsSync(src)) {
          fs.renameSync(src, dst);
        }
      }

      if (fs.existsSync(this.filePath)) {
        fs.renameSync(this.filePath, `${this.filePath}.1`);
      }
    } catch {
      // Keep logging resilient even if a file handle briefly holds an archive on Windows
    } finally {
      this.currentSize = 0;
    }
  }

  writeRaw(chunk: Buffer | string): void {
    const buf = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk, 'utf-8');
    if (buf.length === 0) return;

    if (this.currentSize > 0 && this.currentSize + buf.length > this.maxBytes) {
      this.rotate();
    }

    try {
      fs.appendFileSync(this.filePath, buf);
      this.currentSize += buf.length;
    } catch {
      // Never crash main process on log disk errors
    }
  }

  log(level: 'INFO' | 'WARN' | 'ERROR', message: string): void {
    const line = `[${new Date().toISOString()}] [${level}] ${message}\n`;
    this.writeRaw(line);
  }

  info(message: string): void {
    this.log('INFO', message);
  }

  warn(message: string): void {
    this.log('WARN', message);
  }

  error(message: string): void {
    this.log('ERROR', message);
  }
}

export function resolveLogFilePath(logDir: string, target: 'backend' | 'desktop'): string {
  const filename = target === 'backend' ? 'backend.log' : 'desktop.log';
  return path.join(logDir, filename);
}

export function readLogTail(
  logDir: string,
  target: 'backend' | 'desktop',
  lines = 200
): { ok: boolean; content: string; path: string } {
  const filePath = resolveLogFilePath(logDir, target);
  const clampedLines = Math.max(1, Math.min(2000, Math.floor(Number(lines) || 200)));

  if (!fs.existsSync(filePath)) {
    return { ok: true, content: '', path: filePath };
  }

  try {
    const raw = fs.readFileSync(filePath, 'utf-8');
    const allLines = raw.split(/\r?\n/);
    // Trim trailing empty element caused by final newline
    if (allLines.length > 0 && allLines[allLines.length - 1] === '') {
      allLines.pop();
    }
    const tail = allLines.slice(-clampedLines).join('\n');
    return { ok: true, content: tail, path: filePath };
  } catch (err: unknown) {
    const msg = err instanceof Error ? err.message : String(err);
    return { ok: false, content: `Unable to read log file: ${msg}`, path: filePath };
  }
}
