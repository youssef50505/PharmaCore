import { fileURLToPath, URL } from 'node:url';
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';

// JsBarcode's published bundle carries every barcode symbology (~25 KB gzip of dead code).
// The app only prints CODE128, so build JsBarcode from source with a CODE128-only symbology table.
const code128Only = {
  name: 'jsbarcode-code128-only',
  enforce: 'pre' as const,
  resolveId(source: string, importer?: string) {
    if (importer && /jsbarcode[\\/]src[\\/]JsBarcode\.js$/.test(importer) && /^\.\/barcodes\/?(index\.js)?$/.test(source)) {
      return fileURLToPath(new URL('./src/shared/lib/code128Only.js', import.meta.url));
    }
    return null;
  },
};

// Every shipped subset css references both .woff2 and legacy .woff fallbacks. woff2 covers all
// supported browsers and the Chromium desktop shell, so strip the .woff duplicates from the build.
const woff2Only = {
  name: 'woff2-only',
  enforce: 'post' as const,
  generateBundle(_options: unknown, bundle: Record<string, unknown>) {
    for (const fileName of Object.keys(bundle)) {
      if (fileName.endsWith('.woff')) delete bundle[fileName];
    }
  },
};

export default defineConfig({
  plugins: [code128Only, woff2Only, react(), tailwindcss()],
  resolve: {
    alias: [
      {
        // tesseract.js requires this polyfill but never uses it (native async/await everywhere);
        // shipping it to every till costs ~7 KB gzip in the vendor chunk.
        find: /^regenerator-runtime\/runtime$/,
        replacement: fileURLToPath(new URL('./src/shared/lib/emptyModule.js', import.meta.url)),
      },
      { find: '@', replacement: fileURLToPath(new URL('./src', import.meta.url)) },
    ],
  },
  build: {
    rolldownOptions: {
      output: {
        codeSplitting: {
          groups: [
            {
              name: 'icons',
              test: /[\\/]node_modules[\\/]lucide-react[\\/]/,
            },
            {
              // tesseract.js is imported by one screen - the box scan - and only when it runs. Left to the `vendor` group
              // below it would sit in every cold start and in the till's own path; named here it becomes its own chunk,
              // fetched the first time someone scans a box. Measured on the 2026-12-12 build: vendor 71.2 -> 66.5 KB, cashier path 172.8 -> 168.1 KB.
              name: 'tesseract',
              test: /[\\/]node_modules[\\/]tesseract\.js[\\/]/,
            },
            {
              // The bilingual sentence tables are read only when a refusal needs one, and they are ~22 KB of source.
              // They live under src/shared/api, so without this line the `shared` group below sweeps them back into the
              // chunk every cold start downloads (measured: it did exactly that). Named here they travel as their own
              // chunk, fetched the first time a screen has to say why something was refused.
              name: 'sentences',
              test: /[\\/]src[\\/]shared[\\/]api[\\/](?:errorMessages|inventoryErrors|deliveryErrors)\.ts$/,
            },
            {
              // Shared app code in one chunk: separate per-file chunks cost ~2.7 KB gzip in stream overhead (448 vs 451 KB total).
              name: 'shared',
              test: /[\\/]src[\\/]shared[\\/]/,
            },
            {
              // Everything else from node_modules (react, router, ...) in one chunk: fewer chunks, less stream overhead (-1.2 KB gzip total).
              name: 'vendor',
              test: /[\\/]node_modules[\\/](?!(?:lucide-react)[\\/])/,
            },
          ],
        },
      },
    },
  },
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
    },
  },
});
