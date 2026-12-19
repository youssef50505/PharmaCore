import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { createLanGate } from '../src/lifecycle/lanMonitor';
import { buildTargets, getLocalNetworks, type ProbeResult } from '../src/server/discovery';
import { LoopbackServer } from '../src/server/loopback';
import { ServerMonitor } from '../src/server/serverMonitor';
import { isLoopbackHost } from '../src/server/serverUrl';

afterEach(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
});

describe('isLoopbackHost', () => {
  it('accepts localhost, 127.x.x.x and ::1, with or without brackets and in any case', () => {
    for (const h of ['localhost', 'LocalHost', '127.0.0.1', '127.8.9.10', '::1', '[::1]']) expect(isLoopbackHost(h)).toBe(true);
  });
  it('refuses LAN, public and look-alike hosts', () => {
    for (const h of ['192.168.1.5', '10.0.0.1', '128.0.0.1', '1127.0.0.1', 'localhost.evil.example', 'example.com', '']) {
      expect(isLoopbackHost(h)).toBe(false);
    }
  });
});

describe('getLocalNetworks', () => {
  it('keeps only external private IPv4 interfaces', () => {
    vi.spyOn(os, 'networkInterfaces').mockReturnValue({
      lo: [{ address: '127.0.0.1', netmask: '255.0.0.0', family: 'IPv4', internal: true, mac: '', cidr: null }],
      eth0: [
        { address: '192.168.1.20', netmask: '255.255.255.0', family: 'IPv4', internal: false, mac: '', cidr: null },
        { address: 'fe80::1', netmask: 'ffff:ffff:ffff:ffff::', family: 'IPv6', internal: false, mac: '', cidr: null, scopeid: 1 },
      ],
      wan: [{ address: '8.8.4.4', netmask: '255.255.255.0', family: 'IPv4', internal: false, mac: '', cidr: null }],
      vpn: [{ address: '172.20.5.9', netmask: '255.255.0.0', family: 'IPv4', internal: false, mac: '', cidr: null }],
      down: undefined,
    } as unknown as ReturnType<typeof os.networkInterfaces>);
    expect(getLocalNetworks()).toEqual([
      { address: '192.168.1.20', netmask: '255.255.255.0' },
      { address: '172.20.5.9', netmask: '255.255.0.0' },
    ]);
  });
  it('returns nothing on a machine with no network', () => {
    vi.spyOn(os, 'networkInterfaces').mockReturnValue({});
    expect(getLocalNetworks()).toEqual([]);
  });
});

describe('buildTargets (probed by getLocalNetworks output)', () => {
  it('a /24 yields .1 to .254 without the terminal itself', () => {
    const t = buildTargets([{ address: '192.168.1.20', netmask: '255.255.255.0' }], 8000);
    expect(t).toHaveLength(253);
    expect(t[0]).toBe('http://192.168.1.1:8000');
    expect(t[t.length - 1]).toBe('http://192.168.1.254:8000');
    expect(t).not.toContain('http://192.168.1.20:8000');
  });
  it('a /16 is cut to the /24 around the terminal', () => {
    const t = buildTargets([{ address: '172.20.5.9', netmask: '255.255.0.0' }], 8000);
    expect(t[0]).toBe('http://172.20.5.1:8000');
    expect(t).toHaveLength(253);
  });
  it('a /26 keeps its real size, 62 hosts minus itself', () => {
    const t = buildTargets([{ address: '10.0.0.70', netmask: '255.255.255.192' }], 8000);
    expect(t[0]).toBe('http://10.0.0.65:8000');
    expect(t[t.length - 1]).toBe('http://10.0.0.126:8000');
    expect(t).toHaveLength(61);
  });
});

const probeOf = (version: string): ProbeResult => ({
  status: 200,
  latencyMs: 3,
  body: JSON.stringify({ status: 'ok', database: 'ok', system: 'PharmaCore', version }),
});
const DOWN: ProbeResult = { status: 0, latencyMs: 1, body: '', error: 'ECONNREFUSED' };

describe('createLanGate', () => {
  function gate(serverVersion: string, appVersion: string) {
    const logs: string[] = [];
    const g = createLanGate({ getTarget: () => 'http://192.168.1.100:8000', appVersion, log: (m) => logs.push(m) });
    // swap in a fake probe the way the monitor's own tests do
    (g as unknown as { probe: () => Promise<ProbeResult> }).probe = async () => probeOf(serverVersion);
    return { g, logs };
  }
  it('is a monitor told this build version', () => {
    const { g } = gate('1.0.0', '1.0.0');
    expect(g).toBeInstanceOf(ServerMonitor);
    expect(g.snapshot().clientVersion).toBe('1.0.0');
  });
  it('logs a mismatch when the server is on another major.minor', async () => {
    const { g, logs } = gate('1.1.0', '1.0.4');
    const snap = await g.checkNow();
    expect(snap.state).toBe('version_mismatch');
    expect(logs).toHaveLength(1);
    expect(logs[0].startsWith('LAN version mismatch: ')).toBe(true);
  });
  it('logs a note, and stays usable, when only the patch differs', async () => {
    const { g, logs } = gate('1.0.9', '1.0.4');
    const snap = await g.checkNow();
    expect(snap.versionVerdict).toBe('patch');
    expect(snap.state).not.toBe('version_mismatch');
    expect(logs).toHaveLength(1);
    expect(logs[0].startsWith('LAN version note: ')).toBe(true);
  });
  it('logs nothing when versions match', async () => {
    const { g, logs } = gate('1.0.4', '1.0.4');
    await g.checkNow();
    expect(logs).toEqual([]);
  });
  it('without a log function it still works', async () => {
    const g = createLanGate({ getTarget: () => 'http://192.168.1.100:8000', appVersion: '1.0.0' });
    (g as unknown as { probe: () => Promise<ProbeResult> }).probe = async () => probeOf('2.0.0');
    expect((await g.checkNow()).state).toBe('version_mismatch');
  });
});

describe('ServerMonitor.reportSuccess', () => {
  function monitor(results: ProbeResult[]) {
    let i = 0;
    const probe = vi.fn(async () => results[Math.min(i++, results.length - 1)]);
    const m = new ServerMonitor({ getTarget: () => 'http://192.168.1.100:8000', probe, offlineAfter: 1 });
    return { m, probe };
  }
  it('re-checks at once when the monitor thinks the server is offline and is running', async () => {
    vi.useFakeTimers();
    const { m, probe } = monitor([DOWN, probeOf('1.0.0')]);
    m.start();
    await vi.advanceTimersByTimeAsync(10);
    expect(m.snapshot().state).toBe('offline');
    expect(probe).toHaveBeenCalledTimes(1);
    m.reportSuccess();
    await vi.advanceTimersByTimeAsync(10);
    expect(probe).toHaveBeenCalledTimes(2);
    expect(m.snapshot().state).toBe('online');
    m.stop();
  });
  it('does nothing while online, or when the monitor is not running', async () => {
    vi.useFakeTimers();
    const { m, probe } = monitor([probeOf('1.0.0')]);
    m.reportSuccess(); // not running, state unknown
    expect(probe).not.toHaveBeenCalled();
    m.start();
    await vi.advanceTimersByTimeAsync(10);
    expect(m.snapshot().state).toBe('online');
    m.reportSuccess();
    await vi.advanceTimersByTimeAsync(10);
    expect(probe).toHaveBeenCalledTimes(1);
    m.stop();
  });
});

describe('LoopbackServer.url', () => {
  it('is empty before start and http://127.0.0.1:<port> after, empty again after stop', async () => {
    const dist = fs.mkdtempSync(path.join(os.tmpdir(), 'pc-loop-url-'));
    fs.writeFileSync(path.join(dist, 'index.html'), '<html></html>');
    const server = new LoopbackServer({ frontendDist: dist, getApiTarget: () => 'http://127.0.0.1:1', preferredPort: 0 });
    try {
      expect(server.url).toBe('');
      const port = await server.start();
      expect(port).toBeGreaterThan(0);
      expect(server.url).toBe(`http://127.0.0.1:${port}`);
    } finally {
      await server.stop();
      fs.rmSync(dist, { recursive: true, force: true });
    }
    expect(server.url).toBe('');
  });
});
