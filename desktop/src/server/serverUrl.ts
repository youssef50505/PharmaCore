import net from 'node:net';

/**
 * Validation of the LAN server address a terminal is told to talk to (typed by a person, found by discovery,
 * or read from desktop-config.json). The loopback proxy forwards every /api request there, so a bad value
 * must be refused before any request is made, not after.
 */

export interface ParsedServerUrl {
  ok: boolean;
  /** Normalised origin, e.g. `http://192.168.1.100:8000`. Empty when not ok. */
  origin: string;
  hostname: string;
  port: number;
  reason?: string;
}

function fail(reason: string): ParsedServerUrl {
  return { ok: false, origin: '', hostname: '', port: 0, reason };
}

/** True for 10/8, 172.16/12, 192.168/16 (RFC 1918). */
export function isPrivateIPv4(ip: string): boolean {
  if (net.isIPv4(ip) === false) return false;
  const [a, b] = ip.split('.').map(Number);
  return a === 10 || (a === 172 && b >= 16 && b <= 31) || (a === 192 && b === 168);
}

export function isLoopbackHost(host: string): boolean {
  const h = host.replace(/^\[|\]$/g, '').toLowerCase();
  return h === 'localhost' || h === '::1' || (net.isIPv4(h) && h.startsWith('127.'));
}

/**
 * Accepts `http(s)://host[:port]` with an optional trailing slash. Refuses other schemes, credentials in the URL,
 * paths/queries (the proxy adds its own), unspecified (0.0.0.0), multicast/broadcast and link-local addresses
 * (169.254.x.x is where cloud metadata services live). A LAN server normally has a private IP or a `.local` name,
 * but a public host name is allowed so a VPN or dynamic-DNS setup still works.
 */
export function parseServerUrl(input: unknown): ParsedServerUrl {
  if (typeof input !== 'string' || input.trim() === '') return fail('empty');
  let url: URL;
  try {
    url = new URL(input.trim());
  } catch {
    return fail('not a valid URL');
  }
  if (url.protocol !== 'http:' && url.protocol !== 'https:') return fail('only http and https are allowed');
  if (url.username || url.password) return fail('credentials in the URL are not allowed');
  if ((url.pathname !== '/' && url.pathname !== '') || url.search || url.hash) {
    return fail('use the server address only, without a path');
  }
  const hostname = url.hostname.replace(/^\[|\]$/g, '');
  if (!hostname) return fail('missing host');
  if (net.isIPv4(hostname)) {
    const [a, b] = hostname.split('.').map(Number);
    if (a === 0) return fail('0.0.0.0 is not a server address');
    if (a === 169 && b === 254) return fail('link-local addresses are not allowed');
    if (a >= 224) return fail('multicast and broadcast addresses are not allowed');
  } else if (net.isIPv6(hostname)) {
    const h = hostname.toLowerCase();
    if (h === '::' || h.startsWith('fe80') || h.startsWith('ff')) return fail('this IPv6 address is not allowed');
  }
  const port = url.port ? Number(url.port) : url.protocol === 'https:' ? 443 : 80;
  if (!Number.isInteger(port) || port < 1 || port > 65535) return fail('port out of range');
  return { ok: true, origin: url.origin, hostname, port };
}
