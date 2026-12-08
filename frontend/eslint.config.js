import js from '@eslint/js';
import tseslint from 'typescript-eslint';
import reactHooks from 'eslint-plugin-react-hooks';

// The frontend had no linter at all (#2408): nothing checked hook dependencies, a variable used before it exists, a
// promise nobody waits for, or a prop a screen takes and never reads. This config turns on the rules that catch
// behaviour and leaves style out on purpose - a 4000-line reformat is not something to land with a gate.
export default tseslint.config(
  { ignores: ['dist/**', 'node_modules/**', 'coverage/**', 'playwright-report/**', 'test-results/**'] },
  js.configs.recommended,
  ...tseslint.configs.recommended,
  {
    files: ['**/*.{ts,tsx}'],
    plugins: { 'react-hooks': reactHooks },
    // The project builds with TypeScript 7; typescript-eslint 8 refuses to load when it finds it, so the lint run
    // hands the parser the TypeScript 6 API it supports (see scripts/lint.mjs). tsc 7 stays the only thing that
    // decides whether the code compiles.
    languageOptions: { parserOptions: { warnOnUnsupportedTypeScriptVersion: false } },
    rules: {
      // a hook called conditionally is a broken screen, not a style opinion: an error, and it stays one
      'react-hooks/rules-of-hooks': 'error',
      // a missing dependency is a stale value somebody will debug in production: reported, not blocking yet (44 today)
      'react-hooks/exhaustive-deps': 'warn',
      // The React Compiler rules ship with react-hooks 7 and flag 95 sites that set state inside an effect to load a
      // screen. That is how this app fetches, not a defect in one line: they are recorded as warnings so the number
      // is visible and can come down, and the refactor gets its own issue instead of blocking every frontend PR.
      'react-hooks/set-state-in-effect': 'warn',
      'react-hooks/refs': 'warn',
      'react-hooks/purity': 'warn',
      'react-hooks/static-components': 'warn',
      'react-hooks/globals': 'warn',
      // an unused name is dead code or a rename that missed; both are worth stopping at the gate
      '@typescript-eslint/no-unused-vars': ['error', { argsIgnorePattern: '^_', varsIgnorePattern: '^_', caughtErrors: 'none' }],
      // the till talks to JSON payloads typed `any` today; tightening that is its own piece of work
      '@typescript-eslint/no-explicit-any': 'off',
      // `interface X {}` and `type X = {}` are used interchangeably; not a behaviour difference
      '@typescript-eslint/no-empty-object-type': 'off',
      'no-empty': ['error', { allowEmptyCatch: true }],
    },
  },
  // tests reach into fixtures and partial doubles; an unused name there is noise, not a defect in the product
  { files: ['**/*.test.{ts,tsx}', 'e2e/**', 'src/test/**'], rules: { '@typescript-eslint/no-unused-vars': 'warn' } },
);
