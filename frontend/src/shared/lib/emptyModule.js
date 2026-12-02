// Build-time stand-in for `regenerator-runtime/runtime`: tesseract.js/src/index.js requires it
// unconditionally, but no shipped code path ever touches globalThis.regeneratorRuntime (the sources
// use native async/await), so the 25 KB polyfill is dead bytes in every load.
export {};
