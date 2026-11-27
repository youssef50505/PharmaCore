import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { afterEach, describe, expect, it } from 'vitest';
import { RotatingFileLogger, readLogTail, resolveLogFilePath } from '../src/logging/logger';

const tempDirs: string[] = [];

function makeLogDir(): string {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'pharmacore-logs-'));
  tempDirs.push(dir);
  return dir;
}

afterEach(() => {
  while (tempDirs.length > 0) {
    fs.rmSync(tempDirs.pop()!, { recursive: true, force: true });
  }
});

describe('RotatingFileLogger & readLogTail', () => {
  it('rotates archives up to maxArchives when maxBytes is exceeded', () => {
    const logDir = makeLogDir();
    const logPath = resolveLogFilePath(logDir, 'desktop');
    const logger = new RotatingFileLogger({
      filePath: logPath,
      maxBytes: 120,
      maxArchives: 3,
    });

    for (let i = 0; i < 12; i++) {
      logger.info(`entry-${i}-payload-0123456789abcdefghijklmnopqrstuvwxyz`);
    }

    expect(fs.existsSync(logPath)).toBe(true);
    expect(fs.existsSync(`${logPath}.1`)).toBe(true);
    expect(fs.existsSync(`${logPath}.2`)).toBe(true);
    expect(fs.existsSync(`${logPath}.3`)).toBe(true);
    expect(fs.existsSync(`${logPath}.4`)).toBe(false);
  });

  it('reads the last N lines of backend/desktop logs and handles missing files gracefully', () => {
    const logDir = makeLogDir();
    const missing = readLogTail(logDir, 'backend', 50);
    expect(missing.ok).toBe(true);
    expect(missing.content).toBe('');

    const backendLog = new RotatingFileLogger({ filePath: resolveLogFilePath(logDir, 'backend') });
    for (let i = 1; i <= 10; i++) {
      backendLog.writeRaw(`line-${i}\n`);
    }

    const tail = readLogTail(logDir, 'backend', 3);
    expect(tail.ok).toBe(true);
    expect(tail.content).toBe('line-8\nline-9\nline-10');
  });
});
