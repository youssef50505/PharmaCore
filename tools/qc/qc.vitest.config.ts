// Records the fixture bodies the POS-lane tests hand back, so each one can be compared with the shape the
// server really returns. No imports on purpose: this file lives in tools/qc/, where the frontend's
// node_modules is not on the resolution path, so every path is built from this file's own URL.
const frontend = new URL('../../frontend/', import.meta.url).pathname;
const frontendSrc = new URL('../../frontend/src', import.meta.url).pathname;

export default {
  root: frontend,
  resolve: { alias: { '@': frontendSrc } },
  test: {
    pool: 'forks',
    environment: 'jsdom',
    setupFiles: [frontendSrc + '/test/setup.ts', new URL('./qc-capture.ts', import.meta.url).pathname],
    css: false,
    include: [
      'src/modules/pos/**/*.test.tsx',
      'src/modules/customers/**/*.test.tsx',
      'src/modules/shifts/**/*.test.tsx',
    ],
  },
};
