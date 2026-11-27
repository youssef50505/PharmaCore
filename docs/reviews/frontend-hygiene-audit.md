# Frontend hygiene audit (prioritized)

Scope: `frontend/` tooling, config, bundle, structure. Business pages (medicines, stock, POS, customers, expirations) were only read, not changed.

## Baseline (Vite 6, `npm run build`)

- Main JS: 1,153.81 kB (303.68 kB gzip), a single chunk. Vite warns it is over 500 kB.
- CSS: 53.01 kB (9.82 kB gzip). 2241 modules.

## Findings

### P1
1. **No code splitting.** `src/App.tsx` imports all 18 pages statically; there is no `React.lazy`. Fix: lazy route per page with a `Suspense` fallback (the existing spinner), and `manualChunks` for `recharts`, `qrcode`, `jsbarcode`. These libraries are only needed by Reports/Dashboard and Barcode Studio. Expected to cut the initial load a lot. Touches `App.tsx` only, so do it as its own small PR.
2. **No linter.** No ESLint config exists, and CI only runs `tsc` + vitest. Proposal: ESLint flat config with `typescript-eslint`, `react-hooks`, `jsx-a11y` (the UI is RTL/a11y sensitive), added to CI as a separate job.
3. **Unused code is not checked.** `noUnusedLocals` and `noUnusedParameters` are `false`. Turning them on shows 7 errors today: `POSPage.tsx` (`apiDownload`, `maxQty`, `unitsFor`, `UNIT_LABEL`, `activeBranch`), `ShiftsPage.tsx` (`fmtDT`), `SuppliersPage.tsx` (`Clock`). POS is a teammate area, so the cleanup should be done by its owner, then the flags switched on.

### P2
4. **Generated file was tracked.** `frontend/tsconfig.tsbuildinfo` was committed although it is in `.gitignore`. Fixed in #193 (untracked).
5. **Test files are excluded from type checking.** `tsconfig.json` excludes `*.test.ts(x)` and `src/test`, so tests are never type-checked. Proposal: add `tsconfig.test.json` and a `typecheck:test` script.
6. **No formatter config.** Added `.prettierrc.json` and `.prettierignore` in this PR (root `.editorconfig` came from main). No mass reformat is done, to avoid conflicts with open PRs. Run it per file when touched, or once when no PRs are open.
7. **No pre-commit hook.** Proposal: `husky` + `lint-staged` (prettier + eslint on staged files, `tsc` on push). Needs new dev dependencies, so it is a separate PR after the linter.
8. **Missing scripts.** Add `typecheck`, `lint`, `format`, `analyze` (bundle visualizer) to `package.json`.
9. **CI** runs `npm ci` three times (build, tests, e2e). Could be one job with steps, or a shared cache. Also add `npm audit --omit=dev --audit-level=high` as a non-blocking step.
10. **No `engines` field** in `package.json`. CI uses Node 22; set `"engines": {"node": ">=22"}` and an `.nvmrc`.

### P3
11. **Root-level scripts:** `screenshot.mjs` and `screenshot2.mjs` were moved to `frontend/qa/` on main. Done.
12. **Dependencies:** `lucide-react`, `recharts`, `qrcode`, `jsbarcode`, `react` are all used. Ranges use `^`; the lockfile pins them. Run `npm outdated` regularly (Dependabot config proposal below). Not audited for CVEs offline.
13. Add `.github/dependabot.yml` (npm + pip + actions, weekly).

## Folder structure proposal (no moves done)

Current: `src/{components,pages,context,test}` with page components that are large single files. Proposed, in steps, each as its own PR:

```
src/
  app/          App.tsx, router, providers
  features/<name>/   page + its components + tests + api calls
  shared/       DialogBox, Skeleton, hooks, i18n, api client, types
```

Move one feature at a time, only when no open PR touches that feature. Co-locating tests with features is already the practice.

## Planned PR order

1. This PR: hygiene config + this doc.
2. Lazy routes + manual chunks (Lighthouse before/after).
3. ESLint + CI job.
4. Husky + lint-staged.
5. Dependabot, `engines`, `.nvmrc`, scripts.
