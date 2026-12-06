A manager holding `manage_staff` could erase a deny the owner had set on a staff account. `PUT /api/users/{id}/permissions` replaces both lists and the authority check only read `allow`, so `{"allow": [], "deny": []}` from a peer manager returned 200 and left the account with `deny = []`.

Fixes #1377.

## What a pharmacist sees

The owner denies a pharmacist the employees and reports pages. Another manager opens the staff page, saves that account with nothing changed, and the pages come back. Nothing refused it; the audit trail recorded it afterwards, but the request went through. After this change the same save is refused with `permission_deny_exceeds_own`, the two denies are still stored, and the staff page keeps the account out of both pages. The manager can still grant what he holds, deny what he holds, and undo a restriction he set himself.

## The rule, and why the obvious version does not work

The rule now lives in the docstring of `update_user_permissions` so nobody has to rediscover it:

> A non-owner may only add or remove permission entries inside his own permission scope. Adding a deny needs the same "you must hold it" test as granting an allow; removing a deny needs the actor to be the one who placed it.

The first version of this fix was the symmetric scope check alone: a manager may only touch deny keys he holds, mirroring the allow guard. **It does not close the hole.** The manager in the repro is a pharmacist, and the pharmacist role already carries the `employees` and `reports` pages, so he holds both keys and the scope check waves the erase through. Scope cannot tell the owner's deny from the manager's. That is why the fix records authorship: `users.perm_deny_by` holds `{key: user id}`, a manager may only clear a deny he placed himself, and everyone else's deny - the owner's above all - is refused.

Please do not "simplify" this back to the scope check. It reopens #1377 and the test below goes red, which is the point of the test.

## Storage and the safe default

`users.perm_deny_by` is a new nullable Text column (migration `0079_perm_deny_by`), a JSON object mapping each denied key to the user id that placed it. Every deny written before today has no entry, and no entry means "not a manager's": only the owner can clear it. That is the safe direction for pre-existing rows - a manager cannot clear anything that was already there, and the owner loses nothing.

## Red first

On the unmodified tree the new test module fails with the critic's exact sequence:

```
AssertionError: 200 != 403 : {"id":12,"username":"v50c79aae","perm_allow":[],"perm_deny":[]}
```

200, and `perm_deny` empty: both of the owner's denies gone. A second test (a manager adding a deny he does not hold) also fails red. After the fix all five pass.

## Tests

`backend/tests/test_permission_deny_cannot_be_erased.py`, five tests:

1. the critic's exact sequence: owner grants `manage_staff`, owner denies two pages, the manager's empty PUT is refused with `permission_deny_exceeds_own`, the denies are still stored, and the refusal writes no `PERMISSIONS_UPDATED` row (counted before and after);
2. the owner's own empty PUT still works;
3. a manager removing a deny he set himself still succeeds - the rule does not freeze the deny list against its own author;
4. a manager cannot add a deny he does not hold;
5. a manager echoing the deny list back unchanged still succeeds, so the staff page keeps working.

Also run locally: the 21 permission-touching test files plus the migration-review and db-guard files (224 passed), and the 67 files that touch users or permissions (434 passed). One failure in that batch, `test_barcodes_security::test_page_deny_writes_access_denied_audit`, reproduces identically on unmodified `main` with the same file set - pre-existing single-process interference between modules, not this change, and it passes when its file runs alone.

## Audit

`PERMISSIONS_UPDATED` is unchanged and still records `allow=... deny=...` before and after. The refusal happens before anything is written, so a refused request leaves no audit row at all.
