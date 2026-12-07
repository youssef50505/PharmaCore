// Records every fetch a test answers, with the URL, the method and the body it handed back.
import fs from 'node:fs';
import { vi, expect } from 'vitest';

const LOG = process.env.QC_LOG || '/tmp/qc/capture.jsonl';

function log(rec: any) {
  try {
    fs.appendFileSync(LOG, JSON.stringify(rec) + '\n');
  } catch {
    /* the recorder must never fail a test */
  }
}

function currentTestFile(): string {
  try {
    return (expect.getState() as any)?.testPath || '';
  } catch {
    return '';
  }
}

function wrap(fn: any) {
  return async (input: any, init?: any) => {
    const url = typeof input === 'string' ? input : input?.url || String(input);
    const method = String(init?.method || (input && input.method) || 'GET').toUpperCase();
    const res = await fn(input, init);
    try {
      if (res && typeof res.clone === 'function') {
        const body = await res.clone().text();
        if (/^[\[{]/.test(body.trim())) log({ url, method, body, file: currentTestFile() });
      }
    } catch {
      /* unreadable body */
    }
    return res;
  };
}

const origStub = (vi as any).stubGlobal;
const patchedStub = function (key: string, value: any) {
  if (key !== 'fetch' || typeof value !== 'function') return origStub.call(vi, key, value);
  if ((value as any)._isMockFunction) {
    // keep the mock object (its mockImplementation/calls API) and wrap only its implementation
    const impl = (value as any).getMockImplementation();
    const wrapped = wrap(async (input: any, init?: any) => (impl ? impl(input, init) : undefined));
    (value as any).mockImplementation(wrapped);
    return origStub.call(vi, key, value);
  }
  return origStub.call(vi, key, wrap(value));
};
try {
  (vi as any).stubGlobal = patchedStub;
} catch {
  Object.defineProperty(vi, 'stubGlobal', { value: patchedStub, configurable: true, writable: true });
}

// Belt and braces: the Response constructor still sees every body even if a test swaps fetch another way.
const Orig = globalThis.Response as any;
class QcResponse extends Orig {
  constructor(body?: any, init?: any) {
    super(body, init);
    if (typeof body === 'string' && /^[\[{]/.test(body.trim())) log({ body, stack: new Error().stack });
  }
}
(globalThis as any).Response = QcResponse;
