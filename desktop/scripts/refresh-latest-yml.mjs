// Regenerate desktop/release/latest.yml and the .blockmap after the installer is re-signed.
// electron-builder writes both for the UNSIGNED exe; signing changes the bytes, so the feed
// would otherwise point at hashes that no longer match and auto-update would reject the file.
//
// Usage: node scripts/refresh-latest-yml.mjs <path-to-signed-installer.exe>
// Expects <exe>.blockmap to be regenerated first (npx app-builder blockmap -i exe -o exe.blockmap),
// and reads the version from desktop/package.json.
import { createHash } from 'node:crypto';
import { readFileSync, writeFileSync, statSync } from 'node:fs';
import { basename, dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const exe = process.argv[2];
if (!exe) {
  console.error('usage: node scripts/refresh-latest-yml.mjs <installer.exe>');
  process.exit(2);
}

const pkg = JSON.parse(readFileSync(join(dirname(fileURLToPath(import.meta.url)), '..', 'package.json'), 'utf8'));
const version = pkg.version;
const name = basename(exe);
const blockmapPath = `${exe}.blockmap`;

const sha512 = createHash('sha512').update(readFileSync(exe)).digest('base64');
const size = statSync(exe).size;
let blockMapSize;
try {
  blockMapSize = statSync(blockmapPath).size;
} catch {
  console.error(`missing ${blockmapPath} - regenerate it first (npx app-builder blockmap -i <exe> -o <exe>.blockmap)`);
  process.exit(2);
}

const yml = [
  `version: ${version}`,
  `files:`,
  `  - url: ${name}`,
  `    sha512: ${sha512}`,
  `    size: ${size}`,
  `    blockMapSize: ${blockMapSize}`,
  `path: ${name}`,
  `sha512: ${sha512}`,
  `releaseDate: '${new Date().toISOString()}'`,
  '',
].join('\n');

const out = join(dirname(exe), 'latest.yml');
writeFileSync(out, yml);
console.log(`wrote ${out} for ${name} v${version} (${size} bytes, blockmap ${blockMapSize} bytes)`);
