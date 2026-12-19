# What the re-root did to the API: nothing was lost

On 12 December the question came up twice: did the re-root of 28 November drop routes? A line was missing from a
printed statement, and a test named `POST /api/medicines/{id}/confirm-packaging`, a route that answers nothing. So the
route surface of the two trees was compared properly, and the answer is that **no route disappeared**.

## How it was measured

`app.routes` is the authority: the table FastAPI mounts, with every router prefix applied. A regex over decorators is
not the same list - it misses prefixes and it counts a route that no module ever includes.

`backend/scripts/route_table.py` dumps that table as JSON for a checkout. Run it once per commit, in a worktree each:

```bash
git worktree add /tmp/before <commit-before-the-re-root>
python3 backend/scripts/route_table.py --root /tmp/before > /tmp/before.json
python3 backend/scripts/route_table.py --root . > /tmp/after.json
```

Then compare `(method, path)` pairs. Import only: no database is touched.

## The numbers

| | routes (method + path) |
|---|---|
| pre-re-root `62b4db36` (28 Nov 18:42) | 190 |
| main `de99947c` (12 Dec 06:27) | 318 |

- All 190 pre-re-root routes are still served, with the same method and the same path template. Zero disappeared, zero
  moved; the surface grew by 128.
- The frontend writes 316 distinct `/api` paths; every one of them resolves to a route on main today.
- `POST /api/medicines/{id}/confirm-packaging` was never in either tree - a grep for `packaging` over the whole
  pre-re-root backend finds nothing - so the row that named it was written from memory, not from the code.

## The baseline this was measured against

The last commit on the pre-re-root line is `1c7e6d02` (28 Nov 18:43), and **it does not import**: `NameError:
MAX_LIMIT` in `backend/app/modules/eptts/api/eptts_api.py`. Its 7 checks were all red, the re-root commit `563f3aab`
that replaced the history was pushed with no checks at all, and main could not start until `04bd0053c` (21:28) put the
import back - two hours and thirty-two minutes later.

So the inventory uses `62b4db36`, the newest pre-re-root commit that imports. Its decorator count and `1c7e6d02`'s are
both 186, so no route differs between the two.

`backend/tests/test_app_imports_without_a_database.py` now catches that class of break in about a second, and a ruleset
on `main` requires the five core checks before an update lands.
