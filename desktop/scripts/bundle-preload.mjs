/**
 * Bundles src/preload.ts into one self-contained dist/preload.js.
 *
 * The main window runs with `sandbox: true`. A sandboxed preload can only require `electron` and a few Node
 * built-ins, not its sibling files, so the channel names and types it imports must be inlined. tsc still runs first
 * (type checking and the other modules); this step overwrites the preload it emitted.
 */
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { build } from 'esbuild';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

await build({
  entryPoints: [path.join(root, 'src', 'preload.ts')],
  outfile: path.join(root, 'dist', 'preload.js'),
  bundle: true,
  platform: 'node',
  format: 'cjs',
  target: 'node22',
  external: ['electron'],
  logLevel: 'warning',
});
console.log('preload bundled -> dist/preload.js');
