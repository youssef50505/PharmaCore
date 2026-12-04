/**
 * The Sentry entry point the desktop shell uses.
 *
 * `scripts/bundle-monitoring.mjs` bundles this file, with the SDK inside it, into `dist/monitoring/sdk.js`. The
 * installer therefore carries only the code that is actually reachable from here instead of the whole SDK tree
 * (source maps, the Sentry CLI, the bundler plugins and their parser are build-time only). The import in `sentry.ts`
 * stays `./sdk`, so TypeScript checks it against this file and the packaged app loads the bundle.
 */
export { init, captureException, flush } from '@sentry/node';
