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

export default defineConfig({
  plugins: [code128Only, react(), tailwindcss()],
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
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
              // Shared app code in one chunk: separate per-file chunks cost ~2.7 KB gzip in stream overhead (448 vs 451 KB total).
              name: 'shared',
              test: /[\\/]src[\\/]shared[\\/]/,
            },
            {
              // Everything else from node_modules (react, router, ...) in one chunk: fewer chunks, less stream overhead (-1.2 KB gzip total).
              name: 'vendor',
              test: /[\\/]node_modules[\\/](?!(?:recharts|d3-[^\\/]+|victory-vendor|lucide-react)[\\/])/,
            },
            {
              name: 'charts',
              test: /[\\/]node_modules[\\/](recharts|d3-[^\\/]+|victory-vendor)[\\/]/,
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
