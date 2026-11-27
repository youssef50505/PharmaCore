#!/usr/bin/env node
/**
 * Zero-dependency icon generator for PharmaCore ERP Desktop.
 * Uses only Node built-ins (node:zlib, node:fs, node:path) to synthesize:
 *  - assets/icon.png  (512x512 RGBA PNG)
 *  - assets/tray.png  (32x32 RGBA PNG)
 *  - assets/icon.ico  (Multi-size Windows ICO containing 16, 32, 48, 64, 128, 256 px PNG frames)
 */
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import zlib from 'node:zlib';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const ASSETS_DIR = path.resolve(__dirname, '..', 'assets');

// Precompute IEEE 802.3 CRC32 lookup table for PNG chunks
const CRC_TABLE = new Uint32Array(256);
for (let i = 0; i < 256; i++) {
  let c = i;
  for (let k = 0; k < 8; k++) {
    c = (c & 1) !== 0 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
  }
  CRC_TABLE[i] = c >>> 0;
}

function crc32(buf) {
  let c = 0xffffffff;
  for (let i = 0; i < buf.length; i++) {
    c = CRC_TABLE[(c ^ buf[i]) & 0xff] ^ (c >>> 8);
  }
  return (c ^ 0xffffffff) >>> 0;
}

function makePngChunk(type, data) {
  const typeBuf = Buffer.from(type, 'ascii');
  const lenBuf = Buffer.alloc(4);
  lenBuf.writeUInt32BE(data.length, 0);
  const crcInput = Buffer.concat([typeBuf, data]);
  const crcBuf = Buffer.alloc(4);
  crcBuf.writeUInt32BE(crc32(crcInput), 0);
  return Buffer.concat([lenBuf, typeBuf, data, crcBuf]);
}

function encodePngRgba(width, height, rgba) {
  const signature = Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]);

  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(width, 0);
  ihdr.writeUInt32BE(height, 4);
  ihdr[8] = 8; // bit depth
  ihdr[9] = 6; // RGBA
  ihdr[10] = 0; // deflate
  ihdr[11] = 0; // filter
  ihdr[12] = 0; // no interlace

  const stride = width * 4;
  const raw = Buffer.alloc((stride + 1) * height);
  for (let y = 0; y < height; y++) {
    const rowStart = y * (stride + 1);
    raw[rowStart] = 0; // filter type 0 (None)
    rgba.copy(raw, rowStart + 1, y * stride, (y + 1) * stride);
  }

  const compressed = zlib.deflateSync(raw, { level: 9 });

  return Buffer.concat([
    signature,
    makePngChunk('IHDR', ihdr),
    makePngChunk('IDAT', compressed),
    makePngChunk('IEND', Buffer.alloc(0)),
  ]);
}

function clamp01(v) {
  return v < 0 ? 0 : v > 1 ? 1 : v;
}

function smoothstep(edge0, edge1, x) {
  const t = clamp01((x - edge0) / (edge1 - edge0));
  return t * t * (3 - 2 * t);
}

// Signed distance to a rounded box centered at (cx, cy) with half-extents (bx, by) and corner radius r
function sdRoundedBox(x, y, cx, cy, bx, by, r) {
  const qx = Math.abs(x - cx) - bx + r;
  const qy = Math.abs(y - cy) - by + r;
  const ox = Math.max(qx, 0);
  const oy = Math.max(qy, 0);
  return Math.hypot(ox, oy) + Math.min(Math.max(qx, qy), 0) - r;
}

// Signed distance to a pharmacy shield silhouette in normalized [-1, 1] coordinates
function sdShield(x, y) {
  const ax = Math.abs(x);
  // Top rounded shoulders, tapering gracefully to a pointed clinical shield bottom
  const widthAtY =
    y < 0.05
      ? 0.78
      : 0.78 * Math.pow(clamp01(1 - (y - 0.05) / 0.86), 0.58);
  const topDist = -0.82 - y;
  const bottomDist = y - 0.84;
  const sideDist = ax - widthAtY;
  // Blend cleanly with rounded box at top
  const upperBox = sdRoundedBox(x, y, 0, -0.1, 0.78, 0.72, 0.22);
  if (y < 0.05) return upperBox;
  return Math.max(topDist, bottomDist, sideDist * 0.85);
}

/**
 * Sample PharmaCore brand icon in normalized coordinates u, v in [-1, 1].
 * Clinical Teal (#0f766e -> #115e59 -> #14b8a6 accent) with white medical cross and mortar bowl.
 */
function sampleBrandPixel(u, v, isTray) {
  // Base squircle badge
  const badgeDist = sdRoundedBox(u, v, 0, 0, 0.9, 0.9, isTray ? 0.34 : 0.28);
  const aa = isTray ? 0.07 : 0.018;
  const badgeAlpha = 1 - smoothstep(-aa, aa, badgeDist);
  if (badgeAlpha <= 0.001) {
    return [0, 0, 0, 0];
  }

  // Diagonal clinical teal gradient (#0d9488 top-left -> #0f766e center -> #083344 bottom-right)
  const g = clamp01((u * 0.45 + v * 0.55 + 1) * 0.5);
  let r = 13 * (1 - g) + 10 * g;
  let gr = 148 * (1 - g) + 64 * g;
  let b = 136 * (1 - g) + 66 * g;

  // Subtle top-left luminous highlight
  const glow = Math.exp(-((u + 0.38) ** 2 + (v + 0.45) ** 2) * 2.1) * 0.22;
  r += (94 - r) * glow;
  gr += (234 - gr) * glow;
  b += (212 - b) * glow;

  // Inner shield outline / subtle depth for full-size icons
  if (!isTray) {
    const shieldDist = sdShield(u, v);
    const innerFill = 1 - smoothstep(-0.02, 0.02, shieldDist);
    r = r * (1 - innerFill * 0.14) + 15 * (innerFill * 0.14);
    gr = gr * (1 - innerFill * 0.14) + 118 * (innerFill * 0.14);
    b = b * (1 - innerFill * 0.14) + 110 * (innerFill * 0.14);

    // Subtle mint rim around the shield
    const rim = 1 - smoothstep(0.0, 0.032, Math.abs(shieldDist + 0.015));
    r += (94 - r) * rim * 0.42;
    gr += (234 - gr) * rim * 0.42;
    b += (212 - b) * rim * 0.42;
  }

  // Crisp white Pharmacy Cross (slightly raised on full icon to leave room for subtle mortar bowl)
  const cy = isTray ? 0.0 : -0.07;
  const armLen = isTray ? 0.54 : 0.44;
  const armThick = isTray ? 0.19 : 0.155;
  const armRad = isTray ? 0.08 : 0.065;
  const vBar = sdRoundedBox(u, v, 0, cy, armThick, armLen, armRad);
  const hBar = sdRoundedBox(u, v, 0, cy, armLen, armThick, armRad);
  const crossDist = Math.min(vBar, hBar);
  const crossAlpha = 1 - smoothstep(-aa, aa, crossDist);

  // Subtle soft drop shadow beneath cross
  const shadowDist = Math.min(
    sdRoundedBox(u, v - 0.04, 0, cy, armThick, armLen, armRad),
    sdRoundedBox(u, v - 0.04, 0, cy, armLen, armThick, armRad)
  );
  const shadowAlpha = (1 - smoothstep(-0.04, 0.06, shadowDist)) * 0.25 * (1 - crossAlpha);
  r *= 1 - shadowAlpha;
  gr *= 1 - shadowAlpha;
  b *= 1 - shadowAlpha;

  // Composite white cross
  r += (248 - r) * crossAlpha;
  gr += (252 - gr) * crossAlpha;
  b += (252 - b) * crossAlpha;

  // Subtle teal center pulse dot & mint mortar crescent on larger icons
  if (!isTray) {
    // Mortar bowl accent bar under cross
    const bowlDist = sdRoundedBox(u, v, 0, 0.51, 0.28, 0.055, 0.045);
    const bowlAlpha = 1 - smoothstep(-aa, aa, bowlDist);
    r += (153 - r) * bowlAlpha * 0.92;
    gr += (246 - gr) * bowlAlpha * 0.92;
    b += (228 - b) * bowlAlpha * 0.92;

    // Subtle crisp outer border on badge
    const border = 1 - smoothstep(0.0, 0.035, Math.abs(badgeDist + 0.02));
    r += (94 - r) * border * 0.35;
    gr += (234 - gr) * border * 0.35;
    b += (212 - b) * border * 0.35;
  }

  return [
    Math.round(clamp01(r / 255) * 255),
    Math.round(clamp01(gr / 255) * 255),
    Math.round(clamp01(b / 255) * 255),
    Math.round(clamp01(badgeAlpha) * 255),
  ];
}

function renderIconRgba(size, isTray = false) {
  const rgba = Buffer.alloc(size * size * 4);
  // 2x2 supersampling for crisp anti-aliased edges
  const offsets = [-0.25, 0.25];
  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      let sr = 0;
      let sg = 0;
      let sb = 0;
      let sa = 0;
      for (const oy of offsets) {
        for (const ox of offsets) {
          const u = ((x + 0.5 + ox) / size) * 2 - 1;
          const v = ((y + 0.5 + oy) / size) * 2 - 1;
          const [r, g, b, a] = sampleBrandPixel(u, v, isTray);
          const af = a / 255;
          sr += r * af;
          sg += g * af;
          sb += b * af;
          sa += af;
        }
      }
      const idx = (y * size + x) * 4;
      if (sa > 0.0001) {
        rgba[idx] = Math.min(255, Math.round(sr / sa));
        rgba[idx + 1] = Math.min(255, Math.round(sg / sa));
        rgba[idx + 2] = Math.min(255, Math.round(sb / sa));
        rgba[idx + 3] = Math.min(255, Math.round((sa / 4) * 255));
      }
    }
  }
  return rgba;
}

function encodeIco(frames) {
  // frames: Array<{ size: number, png: Buffer }>
  const count = frames.length;
  const header = Buffer.alloc(6);
  header.writeUInt16LE(0, 0); // reserved
  header.writeUInt16LE(1, 2); // type = 1 (ICO)
  header.writeUInt16LE(count, 4);

  const dirEntries = [];
  let offset = 6 + count * 16;

  for (const frame of frames) {
    const entry = Buffer.alloc(16);
    entry[0] = frame.size >= 256 ? 0 : frame.size;
    entry[1] = frame.size >= 256 ? 0 : frame.size;
    entry[2] = 0; // palette count
    entry[3] = 0; // reserved
    entry.writeUInt16LE(1, 4); // color planes
    entry.writeUInt16LE(32, 6); // bits per pixel
    entry.writeUInt32LE(frame.png.length, 8);
    entry.writeUInt32LE(offset, 12);
    dirEntries.push(entry);
    offset += frame.png.length;
  }

  return Buffer.concat([header, ...dirEntries, ...frames.map((f) => f.png)]);
}

function main() {
  fs.mkdirSync(ASSETS_DIR, { recursive: true });

  // 1. icon.png (512x512)
  const icon512Png = encodePngRgba(512, 512, renderIconRgba(512, false));
  fs.writeFileSync(path.join(ASSETS_DIR, 'icon.png'), icon512Png);

  // 2. tray.png (32x32 high-contrast clinical teal cross)
  const tray32Png = encodePngRgba(32, 32, renderIconRgba(32, true));
  fs.writeFileSync(path.join(ASSETS_DIR, 'tray.png'), tray32Png);

  // 3. icon.ico (multi-size Windows ICO: 16, 32, 48, 64, 128, 256)
  const icoSizes = [16, 32, 48, 64, 128, 256];
  const icoFrames = icoSizes.map((size) => ({
    size,
    png: encodePngRgba(size, size, renderIconRgba(size, size <= 32)),
  }));
  const icoBuf = encodeIco(icoFrames);
  fs.writeFileSync(path.join(ASSETS_DIR, 'icon.ico'), icoBuf);

  console.log(
    `Generated PharmaCore Desktop icons in ${ASSETS_DIR}: icon.png (${icon512Png.length}B), tray.png (${tray32Png.length}B), icon.ico (${icoBuf.length}B, sizes: ${icoSizes.join(',')})`
  );
}

main();
