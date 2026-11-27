import '@testing-library/jest-dom/vitest';
import { cleanup } from '@testing-library/react';
import { afterEach, beforeEach } from 'vitest';

afterEach(() => {
  cleanup();
});

beforeEach(() => {
  localStorage.clear();
  // The product defaults to Arabic; the component tests were written against English copy,
  // so pin the browser language per test instead of touching every page test.
  localStorage.setItem('pharmacore_lang', 'en');
});
