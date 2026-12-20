import '@testing-library/jest-dom/vitest';
import { cleanup } from '@testing-library/react';
import { afterEach, beforeEach } from 'vitest';
import { forgetCatalogue } from '@/shared/api/catalogue';

afterEach(() => {
  cleanup();
});

beforeEach(() => {
  // The catalogue is held per branch for the life of the window; a test must not inherit the previous test's list.
  forgetCatalogue();
  localStorage.clear();
  // The product defaults to Arabic; the component tests were written against English copy,
  // so pin the browser language per test instead of touching every page test.
  localStorage.setItem('pharmacore_lang', 'en');
});
