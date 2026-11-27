import { describe, expect, it } from 'vitest';
import { isPrivateIPv4, parseServerUrl } from '../src/server/serverUrl';

describe('parseServerUrl', () => {
  it('normalises a plain LAN address', () => {
    expect(parseServerUrl(' http://192.168.1.100:8000/ ')).toMatchObject({ ok: true, origin: 'http://192.168.1.100:8000', port: 8000 });
    expect(parseServerUrl('http://pharmacy-server.local')).toMatchObject({ ok: true, origin: 'http://pharmacy-server.local', port: 80 });
    expect(parseServerUrl('https://pharma.example.com')).toMatchObject({ ok: true, port: 443 });
  });

  it.each([
    ['', 'empty'],
    ['not a url', 'valid'],
    ['ftp://192.168.1.5:8000', 'http'],
    ['file:///etc/passwd', 'http'],
    ['javascript:alert(1)', 'http'],
    ['http://user:pw@192.168.1.5:8000', 'credentials'],
    ['http://192.168.1.5:8000/api', 'path'],
    ['http://192.168.1.5:8000/?x=1', 'path'],
    ['http://169.254.169.254', 'link-local'],
    ['http://0.0.0.0:8000', '0.0.0.0'],
    ['http://224.0.0.1:8000', 'multicast'],
    ['http://255.255.255.255', 'multicast'],
    ['http://[fe80::1]:8000', 'IPv6'],
    ['http://192.168.1.5:99999', 'valid'],
  ])('refuses %s', (input, why) => {
    const r = parseServerUrl(input);
    expect(r.ok).toBe(false);
    expect(r.reason).toContain(why);
  });

  it('refuses non-strings', () => {
    expect(parseServerUrl(undefined).ok).toBe(false);
    expect(parseServerUrl(42).ok).toBe(false);
  });

  it('knows private ranges', () => {
    for (const ip of ['10.0.0.1', '172.16.5.5', '172.31.255.1', '192.168.0.9']) expect(isPrivateIPv4(ip)).toBe(true);
    for (const ip of ['172.32.0.1', '8.8.8.8', '192.169.1.1', 'abc']) expect(isPrivateIPv4(ip)).toBe(false);
  });
});
