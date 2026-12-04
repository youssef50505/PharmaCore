/**
 * Bundles src/monitoring/sdk.ts, with @sentry/node inside it, into one dist/monitoring/sdk.js.
 *
 * The SDK is a devDependency for exactly this reason: the installer should carry the code the shell can actually
 * reach, not the SDK's whole tree. Source maps, the Sentry CLI, the bundler plugins and their parser are build-time
 * only and make up about 40 MB unpacked. tsc runs first and emits a small re-export here; this step replaces it, so
 * the `import('./sdk')` in sentry.ts keeps its types and the packaged app loads the bundle.
 */
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { build } from 'esbuild';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

const result = await build({
  entryPoints: [path.join(root, 'src', 'monitoring', 'sdk.ts')],
  outfile: path.join(root, 'dist', 'monitoring', 'sdk.js'),
  bundle: true,
  platform: 'node',
  format: 'cjs',
  target: 'node22',
  external: ['electron'],
  minify: true,
  legalComments: 'none',
  sourcemap: false,
  metafile: true,
  logLevel: 'warning',
});

const bytes = Object.values(result.metafile.outputs)[0]?.bytes ?? 0;
console.log(`sentry sdk bundled -> dist/monitoring/sdk.js (${(bytes / 1024).toFixed(0)} KB)`);
