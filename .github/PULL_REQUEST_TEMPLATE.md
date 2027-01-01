## What and why

Closes #<!-- required: the issue number, as a number. A pull request that fixes an issue and leaves this line empty
leaves that issue open, and the queue then counts finished work as undone - on 2026-12-19, 35 of 351 open issues had a
merged commit naming them and 14 were fixed and green. If this PR closes no issue, write `Closes #none` and one line
saying why; do not invent a number to fill the line. -->

- **Item this closes:** <!-- G1..G16 from #2151, "code read", or "none" -->
- **Files:** <!-- N modified + M new. A new file must be in the diff: `git add -N` before you diff, and check it is
  in the list above - `git diff` does not include untracked files, so a new test can be missing from the patch -->
- **Fail-before:** <!-- the assertion text: red before the fix, green after. "Not applicable" if this is not a fix -->

## Lane and risk

- Lane: 
- [ ] Touches money, roles, stock or the schema? If yes, the owner answered here: 
- [ ] Bumps the version? That publishes a release. Only with the owner's yes.

## How I tested

- [ ] Backend tests for the files I touched pass
- [ ] `npx tsc -b`, `npm run build` and `npm run test` pass (frontend changes)
- [ ] Checked the Arabic UI in a browser (screenshot attached for UI changes)
- [ ] New or changed behaviour has a test (bug fixes: the test fails without the fix)
- [ ] CI is green (17 jobs) before this is merged
- [ ] No secrets, database files or build output committed

## Rollback

How to undo this if it goes wrong (usually: revert this PR):

## Notes for the reviewer
