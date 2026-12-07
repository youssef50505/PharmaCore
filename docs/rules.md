# Merge queue and release rules

The rules the merge queue, the release routine and CI triage run on, written down so they outlive the agent that learned them. AGENTS.md says how a change is made; this file says how it is merged, verified and released, and what has already gone wrong once.

Read it before merging anything, before touching a migration, and before cutting a release.

Where a rule names a script, the script lives with whoever runs the queue and not in this repo: the rule is the durable part, the script is one way to keep it.

# PharmaCore merge-queue rules (read with the tick prompt)

## The gate
`python3 the gate script <PR>` — it computes the expected skips itself from the PR's own file list (mirror of
`backend/scripts/ci_changed_paths.py`); `superseded=success`, MISSING, cancelled, failed, or a non-green `changes`
are all failures; `backend (py3.12)` MISSING means still running; a cancelled context is named **inconclusive**.
**Base rule:** a PR whose base is not `main` and whose base commit is not yet an ancestor of `main` is refused
(`git merge-base --is-ancestor`; unknown also refused). Tests: `the gate script tests` (13).

## Order (main, 08:38, 07 Dec) - impact, not FIFO
0. **The `fix/slip-seller-identity` column (main, 08:45):** #1841 (and #1834, #1835) merge **into the branch**
   `fix/slip-seller-identity`, not into main; then #1813 lands on main carrying #1813 + #1835 + #1837 + #1841 + #1901, and
   its PR body must say it closes four issues, not one. **Blocked 08:46:** the branch is red on `frontend-tests` - a new
   `frontend/src/shared/lib/desktop.thermalCoverage.test.tsx` (absent on main) imports `@/modules/pos/components/POSReceiptModal`,
   which `src/architecture.test.ts:23` forbids; the file must move into `modules/pos`. #1813 itself has **no checks at all**
   on b46d4956.

1. **Queue as of 08:50 (main):** (a) P1/P2 money: #1890, #1896, #1897, #1892, #1893, #1894, #1895, #1821, #1824;
   (b) #1813 after a rebuild on `4cf7914a`; (c) #1608 (`7309d342`); (d) #1902 = PR **#1906** (`c130cf43`, rebased on
   `4cf7914a`); (e) **#1793 then #1788, sequentially - they both touch `stock_service.py`**; (f) #1876 then #1905
   (refactor - **first to stop if main goes red**); (g) the rest.
   #1750 landed as `4cf7914a` (3773 commits, 143 open PRs, #1683 closed).

1. **#1750, then #1841 immediately** (main, 08:44: #1841 is P1 measured on main by database evidence - a return voucher
   printed an e-receipt UUID that existed in no table). Then the rest of P1 money: #1890 (credit-note tax), #1821
   (supplier payment), #1824 (expense w/o receipt), #1882 (drawer float - issue only, no PR yet).
   **#1841 and #1835 both sit on `fix/slip-seller-identity` (#1813), so neither can merge before #1813.**
2. P1 not money: #1835 (receipt identity), #1891 (insurance statement; #1875 closes it)
3. #1897 (money fields have no default)
4. P2 money: #1893, #1894, #1895
5. the rest, #1876 last.
A PR whose base is another PR still waits for that PR, whatever its priority.

## After every merge (main, 08:40, 07 Dec)
1. Read the **push run on main** for the new sha. If main is **red**, stop merging entirely and tell main at once.
2. Fix forward: repair the PR that broke it, never revert.
3. **Check every issue the PR was meant to close is actually `closed`** - not that the body mentioned it. #1885
   stayed open after #1887 merged because the body carried no closing keyword.

## The money chain (main, 08:54) - strict order, each on top of the one before
1. `money-field` = PR **#1897** (open) -> 2. `unknown-cost` -> 3. `shift-float` (#1882, account 1005) ->
4. `statutory-screen` (statutory dues + `split`) -> 5. `payroll-mid-month`.
6. `payroll-open-month-screen` (frontend only).
Patches for 2-6 are in `the patch series`. If one conflicts, **rebase the next one, never discard it**.
**4, 5 and 6 are one change logically** (statutory screen + payroll + payroll screen): land them **consecutively on the same
day**, because a statutory screen running on the old payroll numbers is worse than either one alone.

## Waiting on another PR (do not push, do not open a run)
- `unknown-medicine-cost.patch` (15 files, main 08:39, "متدفعهوش دلوقتي") - built on `money-field-no-default` (#1897).
  Waits for #1897 to land, then rebuild on the new main. Adds `batch_cost_required`: check `i18n.py` Arabic + `docs/architecture/api-overview.md` before pushing, or three guards fail.

## Before any patch enters the queue (main, 09:02, 07 Dec)
**Match the patch's production files against the open PRs' file lists.** On 07 Dec a patch fixing #1878 was about to be
queued while PR #1890 fixed the same defect in the same four files and defined `po_tax_share` with a different
signature - a conflict at best, and at worst two functions with one name where the second silently shadows the first.

## New PRs: frozen
From 08:38 (main): do not open a new PR unless it is P1 and touches money. Any new defect is filed as an **issue only**;
the fix waits until the queue is under 10.

## Merging
`the merge script <PR> <40-char head from the API>` — squash pinned to the head, then the #745-style comment.
Never merge 1593, 1682, 1689. Never merge from :00 to :15 past the hour.

## Before every push
1. `the verify-commit script <worktree> <patch> [base]` must print VERIFY OK.
2. `the pre-push check --range <base>..HEAD --root <worktree>` (add `--run` to execute) — it lists the test files that
   mention the API paths and function names the diff changes. Run them; a file the patch never touched can still
   assert the old behaviour (#1793, shard 2/4).
3. One push per branch: batch the changes, do not force-push a new head for a small fix.
4. The sha reported to main is the one on the remote (`git ls-remote`), never the local one.

## Cancelling runs
**One exception (main, 08:36, 07 Dec):** a run whose pull request is **closed or merged** may be cancelled even after
its jobs started - nothing will ever read its checks. The evidence is read from the API, not asserted by me:
`--allow-closed-pr` resolves the branch's PRs (`pulls?head=owner:branch&state=all`) and cancels only when the newest
one is closed/merged. It still refuses `main`, the never-cancel list, an open PR, a branch with no PR at all, and an
unreadable PR state. First used on 47761807513 (`fix/transfer-initial-qty`, PR #1881 closed, 4 started jobs).
**Amended 08:53 (main, decided):** cancel an older main push run **only when the newer one has actually started**
(a job with `started_at`). If the newer one is still `queued` with nothing started, cancel nothing - it may be the run
that gets the slot. And as a standing rule: **do not merge a new PR while a main push run is pending and unstarted.**
Three cancellations on 07 Dec and main went unverified from 07:38 through four merges is what produced this.

**Main push runs (main, 08:40, 07 Dec, verbatim):** "run الـpush على main يتلغي بس لو فيه push run أحدث لنفس الـworkflow
على main أحدث. الأحدث عمره ما يتلغي - مهما طال الانتظار. والسبب في اللوج."
`--allow-superseded-main` does exactly that: same `workflow_id`, a newer `created_at`, and the newest is always refused.
It is not an exception to "never cancel main" - a run for a commit that is no longer main verifies nothing.
Apply it **automatically** whenever a main push run waits more than 15 minutes while an older one is still queued; do not
message main each time. Keep the count for the daily report: `wc -l the cancel log`. More than 3 in a day is a
design problem, not an incident.

`python3 the cancel script <run-ids> --dry-run` first. `status` is a liar: a run reads `queued` while its jobs
are running (measured on 47759489010: created 07:52:23, first job 07:52:38, still "queued" at 07:52:54). The tool
refuses any run with a job that has `started_at`, and refuses when the job list cannot be read. Never cancel runs on
main, #1793, #1762 or #1835. Tests: `the cancel script tests` (10, includes the closed-PR exception).

## Evidence (continued, main 08:47, 07 Dec)
- **Local suites run serially, never in parallel.** `pytest -n 8` and `-n 4 --dist loadfile` break the suite in this
  environment (`sqlite: collection mismatch`, `OperationalError`); `nightly.yml` is serial for the same reason. **A red
  from a run that used `-n` is not evidence of a break** - reject it and ask for a serial rerun. This is worse than a
  real defect: someone will hunt a bug that does not exist.
- **Any PR that rebases or squashes must prove by file that it does not drop main's work:** `git diff origin/main -- <file>`
  showing every deleted line comes from a function that was rewritten, and the other functions are byte-identical.
  Lane 2 did this on #1813 for `pdf.py` (62 deleted lines, all inside a rewritten function).

## Evidence
Red before green, or the PR says plainly why that was impossible. Any frontend green comes from CI, never from me
(no `node_modules` locally). Never state an inference as a measurement.

## Reruns (when the queue frees)
#1848, then #1812, then #1809. #1835 needs a rerun once #1813 lands.

## Before every merge (main, 2026-12-07)
1. **Read the issue behind `Closes #N` and confirm the diff does what it says.** Green says the code runs; it does not
   say the problem is fixed. #1897 was gate-OK and fully green while the HR salary field it claimed to close still
   opened at 10000 and no file under `modules/hr/` was in the diff.
2. **A `Closes` line that does not exist is a lost fix.** #1927 named #1915/#1941/#1942 nowhere in its body; the
   closing keywords went in before the merge, and all three read `closed/completed` afterwards.
3. **After any force-push, check a run exists on the new sha.** A successful push is not evidence that CI ran.
   A PR with no run sits `blocked` forever and nobody knows why. Fix: close and reopen the PR (`pull_request` fires
   on `reopened`). **Then check for the NEWEST queued run on that sha, not that every run passed**: the workflow
   cancels a superseded run by design, so a `cancelled` run seconds after a trigger is expected and is not the
   verdict. `47779677461` was cancelled and `47779769767` is the live one, same sha.
4. **`closes` means the problem is solved, not part of it.** An issue that is the only home of a family of defects
   stays open with `refs` until the last member lands.

## Corrections in issues (main, 2026-12-07)
- An old **number** stays with its date: it was right when measured, and its presence is the trail.
- A **judgment** that measurement disproved is removed, not dated: whoever fixes the issue reads it as current fact
  and builds on it.
- The QC lane has no issue-edit action; every title or body change routes through the merge queue.

## Migrations: one head, always (main, 2026-12-07 10:37)
- **Before merging any PR that adds a migration**, check its `down_revision` is the current real head on main, not an
  older one. The head today is `0085_line_tax_treatment`.
- **After every merge that carries a migration**, run `alembic heads`. Exactly one head is the only acceptable answer.
  Two heads means `alembic upgrade head` fails and every job after it fails. If it prints more than one, stop merging
  and tell main.
- **Known collision in the open queue:** two PRs each create a `0086_` revision -
  `#1970` (`0086_stock_count_adjustment_type`) and `#1937` (`0086_unknown_medicine_cost`). They must never both land
  as `0086`; the second one rebases onto the first's id.
- Older open PRs carry `0087_barcode_kind` (#1751), `0088_eta_branch_identity` (#1753),
  `0089_stock_movement_written_off_value` (#1788); they predate the current queue and their numbers are taken.

## Queue state and order (main, 2026-12-07 10:42-10:45) - read this before the older order sections
- **main is RED on `e2e` at `b7114e3f`** (`pos-stock-toast.spec.ts:36`, failed on retry too). **No merges at all until
  main is green.** main's words: "الطابور مستني أحسن من main مكسور".
- **`#2027` (`43a98143`) is the PR that fixes that red. It merges ALONE, first, the moment its `e2e` check is success.**
  Never in a window with anything else: if it lands with another PR and main goes red again, the cause is unknown.
  Gate OK and `mergeable: true` already measured; only `e2e` was still `in_progress` at 10:45.
- After it: #2004, then one at a time from the ready set. **One PR per window, and no new merge until the previous
  one is green on main.**
- **No stacked PRs (main, 10:42).** Every PR must apply on `b7114e3f` on its own. A PR whose base is another branch
  goes back to its author to regenerate on main. #2002 stays out until #1813 lands. #2008 was rebased onto main for
  this rule.
- Ready set measured at 10:30 (clean + gate OK): #1938, #1956, #1960, #1966, #1968. Blocked on running checks:
  #1959, #1989, #1970, #1986, #1936, #1964.
- Patches on disk, each applying clean on `b7114e3f` on its own, none opened yet: packaging-confirmed-1868-648d913f,
  setup-local-only-1868-4b77c1e0, route-authorization-audit-1868-d5861d1c, route-gate-matrix-1868-v2-54e21b25,
  untested-routes-1868-77fd5ff4, claim-settlement-void-13adc68d, plus test_verified_*.py x9 + support.py.

## Migration numbering is decided at merge time, not at open time (main, 2026-12-07 10:49)
Before merging ANY PR that carries a migration, check all three, every time, even if it was checked before:
1. `alembic heads` on current main prints exactly one head.
2. The PR's `down_revision` is that head exactly - not `0084`, not `0085`, not "the head last week".
3. Its revision number is not used by any other PR - and the scan is over **all open PRs (100 at the time of
   writing), not just the ones in the queue**. #1744 held `0090` and nobody in the queue knew.
First one to merge keeps the number; the rest renumber and re-point `down_revision`. A `down_revision = 0084` needs a
rebase and a new `down_revision`, not a new number.
Measured 2026-12-07: #1751, #1753, #1788 and #1744 all sit on `down_revision = 0084_supplier_credit_note_tax`, so any
of them landing alone forks main at 0084 and orphans 0085.

## Blocked PRs (do not merge)
- **#1966 is blocked (critic verdict, 2026-12-07 10:49).** `paid_by_line` (`app/shared/values.py:77`) weights by
  `line_total + tax_amount`, so with a 20.00 invoice discount the exempt line of a 100/100 mixed bill is credited
  90.59 instead of 90.00 and the taxable line 102.01 instead of 102.60. It also returns unrounded values. It needs
  the weight to be `line_net_after_discount + tax_amount` from the one place that already computes it, rounded
  output, and a mixed-basket test (90.00 / 102.60 / 192.60) before it comes back to the queue.

## One push per branch until the PR is ready (main, 2026-12-07 10:50)
Every push cancels the previous run through the workflow's concurrency group: three pushes are zero evidence and zero
result, and a cosmetic re-run burns a runner somebody else needed. Collect everything the branch needs, then push
once. Measured on `test/qc-money-verified`: `6089fbc4`, `d475f09c` and `8f6d675b` were all cancelled by my own later
pushes, and the PR read `blocked` for a run that never registered.

## Merge by green, not by my order (main, 2026-12-07 10:50)
The queue order is a plan, not a rule. **Whichever PR is fully green goes first.** `#1945` (`f3b1ccdf`) is complete
and green - it goes before #2027 if it is ready first.

## Merge order after the red clears (main, 10:50, 07 Dec)
#2027 -> #1945 -> the rest -> #1966 -> #1968.
#1968 (49e7e7dc) is blocked on #1966: its new docstring documents the correct `paid_by_line` rule while the
code still does the old one, and a doc that describes something that does not exist is worse than none.
#1968's commit message says `(#1967)` - a different issue (purchase-order tax). Fix it to #1968 or drop it
before merging, or #1967 closes while still open.
#1956 is the last one with the critic.

## Any check that counts things fails on what it cannot read (main, 11:00, 07 Dec)
A check that counts things - a lint, a census, a coverage gate - **fails when it cannot parse an item. No silent
skip.** Absence must never be read as a value: a route the scanner cannot read is not "protected", it is *unread*,
and unread is a failure. In a lint, "I do not understand this" has to mean "this fails" - there is no third state.
This is the same disease as the void that stops at one reader and the doc that describes code that does not exist:
something missing read as something correct. It will happen again in every tool we write, so check it first.

## An endpoint test that passes a parameter must assert the value came back (main, 11:01, 07 Dec)
FastAPI ignores an unknown query parameter in silence. `?date=` against an endpoint that takes `day` returns the
server's own day and a 200, so a test that only checks the status is green while testing nothing. Any test that
sends a date, a branch or a status must assert the response carries the value it asked for
(`body["day"] == requested_day`), not just 200.

## Find the twin before you fix anything (main, 11:04, 07 Dec)
When you find a path that does something, **find the path that does the same thing before you touch it.** Today alone:
two stocktakes (`/api/inventory/counts` guarded, `/api/inventory/stocktake` not), two things called settlement
(statutory dues guarded, insurer claim not), two receipt paths in purchasing (`:524`/`:721` check, `:262` does not),
`?date=` vs `day`, `pool` vs `clamp`. The shape is always the same: **the job exists twice, once right and once
wrong, and whoever fixes it finds only one of them.** A fix that covers one twin and leaves the other is worse than
no fix, because the number "fixed" gets written down.

## A migration revision id is at most 32 characters

`alembic_version.version_num` is `character varying(32)` on PostgreSQL. A revision id longer than that fails at the
**last** step of the upgrade - after the migration body has already run - with
`psycopg.errors.StringDataRightTruncation`, and SQLite never notices because it does not enforce the length. So only
the `postgres-migration-drill` job catches it, and it looks like a Postgres-only mystery when it is a naming rule.

Count the revision id, not the file name. 32 is allowed (`0049_sale_items_lot_lookup_index`, `0086_stock_count_adjustment_type`); 33 is not.
Check every open PR's migration when one is fixed - #1788 carries `0089_stock_movement_written_off_value` (37) today.

## A column whose meaning changes needs its readers AND its distributors inventoried
The #2088/#2090 inventory asked "who reads `Sale.subtotal`" and missed "who distributes `Sale.discount_amount`".
`sales_service.py:676-681` started folding the line discount into `Sale.discount_amount`; `reports_medicine._discounted_lines`
(`:26-33`) and `reports_refunds._discount_share_by_line` (`:22-40`) still spread the whole column over lines weighted by
`line_total`, which is already net of the line discount - so the discount was subtracted twice and
`sales-by-medicine` summed to 208.80 against a 216.40 invoice.

Any PR that changes what a column means must inventory both sides: every reader of the column, and every writer that
distributes or re-derives it. Then a guard test that sums the per-item breakdown back to the invoice total, on an invoice
carrying a line discount and an invoice discount together.

## A lane's status report is not evidence of a PR's state
A refactor lane reported #1876, #1905, #1909 and #1919 as still open after all four had merged, because its map was
built before a `git fetch`. Read the head sha, `mergeable_state` and the check-runs from the API before acting on any
"is it open / is it green" claim in a report - including my own earlier notes in a wake prompt. A stale map that only
misreports status is noise; a merge decided on one is a wrong merge.

## One column does not carry two kinds of the same thing
#2090's first shape folded the line discount into `Sale.discount_amount` alongside the invoice discount. Inside the
hour that produced two failures: `sales-by-medicine` double-subtracted it (208.80 of per-item revenue against a
216.40 invoice) because `reports_medicine._discounted_lines` and `reports_refunds._discount_share_by_line` spread the
whole column by `line_total`, which is already net; and `test_split_line_discounts_add_up_to_the_item_discount` went
30 != 29.9, with the golden fixture moving under it.

The approved shape puts each kind in its own column - `SaleItem.discount_amount` for the line, `Sale.discount_amount`
for the invoice, `Sale.subtotal` gross - and sums them where they are shown (`pdf.py`, `reports_employee`), leaving
every distributor untouched. If a column would need its consumers to tell two kinds apart, the column is wrong.

## CI runs `refs/pull/<N>/merge`, so a red old branch is usually the branch, not main
The checkout line in the job log is `git fetch ... +<sha>:refs/remotes/pull/<N>/merge`. Every test runs on the
branch's code merged with **current main**, so a branch built weeks ago is tested against tests and rules that landed
after it. #1718 does not even contain `scripts/pos_golden.py` (1040 lines behind main) and failed the golden fixture
test with a 400 the fixture never sends; merging `origin/main` into it locally made the same test pass 4/4.

Read a red check as "this branch is old" first, and only then as "this code is wrong". Confirm by merging main into the
branch in a scratch worktree and re-running the failing test before touching main or the shared fixture.

## `cancelled` is not green, and the count must be taken on the required contexts at the matching head
A count that treats every conclusion other than `failure` as green said 103 PRs were ready to merge; the real number,
on the five required contexts at the PR's own head, was 72. Count only `completed/success` (plus a skip this gate
proves from the diff), and only for check-runs whose `head_sha` is the head that would merge. Anything else is a
number that reads well and means nothing.

## Two migrations on the same `down_revision` make two heads
#2084 (`0086_expense_input_vat`), #2033 (`0092_claim_settlement_void`) and #2042 (`0093_customer_payment_alloc`) all
declare `down_revision = "0085_line_tax_treatment"`, which is the head on main. Merging two of them leaves `alembic
heads` with two answers and `alembic upgrade head` fails. So the second one to merge must have its `down_revision`
repointed at the first one's revision id, and its number changed with it, before the merge. Run `alembic heads` and
read it as one line before every financial merge.

## A garbled extracted text means the CMap layer, not the font and not the bytes
#1813's receipt test failed on the runner with `'Panadol' not found in '\x00—ةينورتكلإةروتافشميدقاتدعلإنلفقي...'` - the
text pulled out of the PDF was reversed, padded with NULs and unreadable. That is the ToUnicode map
(`_install_logical_tounicode`), not a missing font (the glyphs drew fine) and not a byte comparison (the comparison was
already on text). Read the extracted text itself before concluding anything about fonts, versions or fixtures.

## A "constant query count" test has to cross the chunk boundary or it measures nothing
QC measured #2042's statement at 62 invoices and saw 15/15 queries - constant, so it read as fixed. Measured at 1100
invoices it was 15/23: the statement reads its rows in chunks of 500, so anything past one chunk repeats the query.
Both measurements were right and only the second one tested the claim. A test that says the query count is constant
must run on data that goes past the chunk boundary, otherwise it passes while measuring nothing.

## One chunked site is the budget; two passes over the same rows is what breaks it
main builds the customer statement in 9 queries for a 3-invoice customer and 11 for 1100 invoices - exactly +2, which
is the one place `_movements` chunks (`_credit_sale_moves`, `SaleReturn.sale_id.in_` in blocks of `_CHUNK`). #2042
added a second pass, `_open_invoice_rows`, that reads the same sales, returns and allocations again in its own chunks,
and the same data measured 15/23. The fix is to hand the rows the first pass already fetched to the second reader, not
to raise the test's ceiling: the ceiling is main's own number, and a money PR does not get to move it.

## A number that came from an earlier report is a lead, not a fact - count it from the repo
The "pdf.py stack is 9 PRs" was repeated for hours and was never a list anyone could point at; the repo says 15 open
PRs touch a PDF module or its tests. Before a plan is built on a count, count it again from the source: which PRs are
open, green, and touch the file. The wrong number did not cost anything this time because it was caught, but a batch
sized to a remembered number is a batch that merges the wrong set.

## The PDF stack is not mergeable as it stands - it is 11 dirty branches, not 9 ready ones
Defined by evidence (open, touches `pdf.py` or the PDF tests, not financial, excluding #1813, #2090, #2004), the stack
is #1529 #1628 #1708 #1744 #1814 #1832 #1834 #1835 #1841 #1875 #2002 plus #2094. On 2026-12-07 only #2094 passes the
gate. The other eleven are `mergeable_state: dirty` against main, #1832's `backend (py3.12)` is a failure, and #1529
has a MISSING `changes` context with a skip the gate cannot prove. Rebase first, one at a time, and any real conflict
in `pdf.py` itself goes to main rather than being resolved by choosing a side.

## PDF stack state (2026-12-07 13:01)
#1529 `fix/receipt-pdf-arabic` `28620a0a`: rebase onto 4dea4050 conflicts in `backend/app/shared/pdf.py` (4 blocks) and `sales_service.py`. The shape is two different functions at the same insertion point - main has `_install_logical_tounicode()`, the branch adds `_register_arabic_fonts()` - so the answer is probably "keep both", but main decides. Reported; the worktree a scratch worktree was aborted back to a clean 28620a0a. Remaining: #1628 #1708 #1744 #1814 #1832 #1834 #1835 #1841 #1875 #2002, plus #2094 which is already green and goes in the first batch.
#1529 CORRECTION: main has no Arabic font registration at all - `git grep "_register_arabic_fonts\|Amiri" 4dea4050 -- backend/app/shared/pdf.py` returns nothing, and `build_sale_receipt_pdf` on main takes no `lang`. So #1529 is NOT redundant: it carries the #1497 fix. It cannot be merged by resolving conflicts (blocks 2-5 are the old receipt builder against main new one); it needs `_register_arabic_fonts` and `lang` ported into main builder, `_register_arabic_fonts` before `_install_logical_tounicode`. That is lane work, not queue work.

## PDF stack fingerprint (2026-12-07 13:02, markers: `_qty_text` `receipt_eta_notice` `sold_unit_price_text` `eta=`)
OLD builder (0/4): #1529 `28620a0a` - area 2 ports its font registration into main builder; do not rebase it, do not close it (#1497 is real: main has no Amiri and no `ar_font`).
PRE-ETA (3/4, missing `receipt_eta_notice` and `eta=`): #1628 #1708 #1744 #1814 #1832 - their rebase conflicts exactly in the block #1813 is rewriting, so hold them until #1813 settles. #1744 and #1814 are financial.
NEW builder (4/4): #1834 #1841 #2002 (normal rebase, non-financial) and #1835 #1875 (financial, never in the same batch as the others).
No branch in the stack is dead: nothing gets closed from this scan alone.

## A PR blocked on another PR waits with a deadline, not indefinitely
The five pre-ETA branches (#1628 #1708 #1744 #1814 #1832) are held only because their rebase would conflict in the block #1813 is rewriting. That hold expires at 15:00 on 2026-12-07: if #1813 has not settled (merged or closed) by then, rebase them normally anyway rather than parking five PRs behind one open branch. Any future "waiting on X" hold carries a time it ends.

## The PDF stack is a stack, not independent branches (2026-12-07 13:05)
#1837 #1828 #1497 are open ISSUES (defect reports), not PRs - nothing to merge or close. #1529 is the only independent branch (1 commit, dirty, old builder). #1813 is `fix/slip-seller-identity`, 13 commits, dirty, head d2e880ae. #1835 #1841 #2002 #1834 all have `base.ref = fix/slip-seller-identity`, so they sit on top of #1813 and cannot merge on their own: merging them either refuses (base is not main) or drags the 13 commits with them. Any "new builder, normal rebase" plan for those four is wrong until they are re-based off main after the Arabic-receipt PR lands.

## `base.ref` is checked before any merge: a PR based on something other than `main` is a stack, not a PR
Four open PRs (#1834 #1841 #2002 #1835) have `base.ref = fix/slip-seller-identity`, which is #1813 branch, so merging one of them either refuses (base is not main) or drags #1813 thirteen commits with it. Read `base.ref` first and treat anything that is not `main` as a stack that cannot enter a batch or merge on its own.

## A ratchet test is measured on `origin/main` at rebase time, never on the branch alone
`test_pack_size_expr_one_place.py::test_no_surface_multiplies_the_two_pack_columns_itself` compares the offending modules against a `known` list. #2097 passed it on its own branch and turned main red the moment it merged, because the list had been computed on an older base. Any PR whose test counts files or compares a `known` list must be run against `origin/main` at rebase time, and the verdict comes from the suite on main after the merge, not from the branch. When a merge leaves main red, the report opens with "main red" and names the test, the jobs and the run - never buried in the body.

## A run read while it was queued is not a result - read CI 30 seconds before the merge, not 20 minutes before
I merged #2102 at 13:15 on the strength of a CI read taken at 12:58 when the run was still queued. In between, main went red on the ratchet test. A merge built on a stale CI read is a blind merge: the verdict has to be read immediately before the merge, and a queued or in-progress run means "not yet", never "was fine".

## Before building any patch: fetch, read main, and grep for the file you are about to create
«قبل ما تبني أي باتش: `git fetch` + `git log origin/main --oneline -20`، و`git grep` على اسم الملف اللي هتعمله في main الأول. لو موجود، الشغل متدمج، وده مش تكرار للنفع ده تكرار للوقت.»
Evidence (2026-12-07 13:18): the area-5 backup patch was built on `af3d5eba`, before #1736 landed. `backupFailureText.ts` and its unit test turned out byte-identical to main, and `SecurityBackupPage.tsx` on main already imported and used it, so the patch could not apply at all. The only new piece was one page-level test, opened alone as #2114 (keep it: a test that renders the real page is a guard on the behaviour). This is the same family as the stale `known` list and the run read while queued: work built on an old picture of the repo. Run the check on every patch that arrives, not only on ones that look risky.

## Open PRs I own right now (2026-12-07 13:22)
#2110 settings-unknown-key-422 `3581bff7` (ج1) · #2112 return-screen-posmath `928ed2fe` · #2113 setup-wizard-failure-copy-v2 `d88489bf` · #2114 backup failure-copy page test `146b2874` (test only; the fix itself is #1736 on main) · #2115 alerts pack_cost `6493e27c` · #2116 conftest module env restore `0ee5ebf1` · #2118 pack rule one source `74dc8924` (5 files, replaces the 911f1381 patch; changes a real number: spb=0,tps=10,3 boxes 0 -> 30) · #2119 sale schema extra=forbid `2ade9adf` (breaking, body carries the literal breaking line, last in queue) · #2046 `d802736c` (rebased on 898d637c + marker removed in the same commit; test_verified_pos 14 OK, 3 expected failures).
#2115 and #2118 both touch `backend/app/shared/pack_cost.py` in the same region - whichever merges second needs a rebase.

## Migration order is one at a time with a heads proof (2026-12-07 13:21)
#2084 (0086) merges alone, then `alembic heads` must return a single head; then #2033 after area 4 re-orders it on 0086; then #2042 on 0092. Never two of the three in one batch, and every one of them carries its own single-head proof before the merge.

## main is 2557dcc1 and the ratchet test is green on it (2026-12-07 13:30)
#2107 merged at 13:29:45 (gate read at 13:29:36, merge 9s later) - squash `2557dcc1`, #745 comment 7480622255. `test_pack_size_expr_one_place` runs 8/8 OK on the new sha, including `test_no_surface_multiplies_the_two_pack_columns_itself`. CI run `47810664038` on that sha is still queued: the three jobs that failed in `47805294483` (backend tests py3.13 shard 1/3, backend tests py3.12 shard 2/4, postgres suite shard 6/8) have no verdict yet, and "queued" is not "green".
Queue heads now: #2104 `89ac6e1c` (replaced with the lane's full patch, placeholders included - the separate placeholders patch does not apply and is not needed), #2110 `16c76b79`, #2112 `928ed2fe`, #2113 `d88489bf`, #2114 `146b2874`, #2115 `6493e27c`, #2116 `0ee5ebf1`, #2118 `74dc8924`, #2119 `2ade9adf`, #2120 `b74d9b9b` (thermal receipt, two font files are binary - apply with `git apply --binary` or the faces never land), #2046 `d802736c`.

## What branch protection actually requires, read from the API (2026-12-07 13:42)
`GET /branches/main/protection` on main returns `required_status_checks.contexts = [frontend, frontend-tests, desktop, backend (py3.12), compose-smoke]`, `strict: false`. So `compose-smoke` is REQUIRED, not tip-only, and it runs on pull requests behind a path gate (`changes.backend || changes.docker || changes.run_all`). The `desktop-release.yml` installer job (`build-windows-installer`) runs only on `push: tags v*`, `workflow_dispatch` and `repository_dispatch: [auto-release]` - never on a pull request. Measured cost if both were on PRs: `compose-smoke` 1 min per run (already spent), installer 2-4 min on windows-latest at the 2x multiplier, so ~6-8 billed minutes per PR, plus a SignPath approval wait whose job timeout is 240 minutes. Never answer "is X required" from a comment in ci.yml; the comment there was once wrong.

## Financial queue: #2101 carries the VAT patch and goes before #2086 (2026-12-07 13:42)
#2101 head `a34b1ea5` (was `efa2b2fd`) now carries `vat-book-return-cases` (3 files, no migration, does not touch vat_book.py or report_extras_service.py). #2086 (VAT return screen) was closed to merging and then reopened with head `3b2abc58` after the acceptance numbers were measured on #2101; the order is #2101 first, then #2086 rebased on main, because they share the VAT file. #2122 (ratchet, test-only) merges normally once green.
Baseline discipline that paid off: run the same suite on clean main before calling a patch broken. #2115 and #2118 both looked red (57 tests/1 error, 231 tests/4F+4E) and both are identical to clean main, so neither patch adds a failure; the one alert error is a pre-existing import error in `test_seed_pack_sizes`. A pytest-style test file collects 0 tests under `unittest` - CI runs `python -m pytest`, so check how the file is written before calling it a missing test.

## The installer is now built on the pull request lane, unsigned (#2127, 2026-12-07 13:43)
#2127 head `b13cf4f4` adds `installer-unsigned` to ci.yml: windows-latest, no signing, sidecar + health check + frontend bundle budget + `npm run dist:win`, artifact `installer-unsigned` kept 3 days. Gate is `desktop || docker || run_all` (measured: `desktop/**` sets desktop, `deploy/**` sets docker). Signing stays on desktop-release.yml. Cost ~6-8 billed minutes per qualifying PR (2-4 min wall x2 on windows). The parent's rule: never put the signing job on every PR - SignPath waits for a person up to 3 hours.
Branch protection cannot name `installer-unsigned` until it exists on main: a required context that no run produces blocks every pull request. Add it after the merge, and `test_deploy_files.REQUIRED_CHECKS` already names it (67/67 green with test_ci_changed_paths).
The CI test suite constrains any new job: `timeout-minutes`, a first step literally `- name: Runner` whose very next line is `run:` (put `shell:` after, not between), and an `if:` that is the tip gate plus `changes` flags including `run_all`.

## #2101 rebuilt to the owner's shape (2026-12-07 13:46) and what it constrains
#2101 head `6fb0c4f9` = `efa2b2fd` + `2bfe58f2` (tree identical to `a34b1ea5`, verified by an empty `git diff --stat a34b1ea5 2bfe58f2`) + `6fb0c4f9` (the #2123 link patch). The link uses the EXISTING `return_item_not_on_invoice` at 400 and `sale_not_found` at 404; the earlier version invented a new 409 and the code owner rejected it - consistency with `/api/sales/{id}/returns` wins over a new code for the same condition.
Ordering constraint found by reading the PR file lists: **#2033 touches `backend/app/core/error_codes.py`**, which #2101 also changes, so #2033 rebases and merges AFTER #2101. #2042 touches none of returns_service/values/error_codes. #2119 applies clean on the #2101 branch (different regions of sales_customers.py).
#2130 head `fc609884` turns `test_seed_pack_sizes` from pytest-style into a unittest TestCase (Ran 0 tests -> Ran 4). Locally 3 pass and 1 errors only because this box has no alembic; alembic==1.20.1 is in backend/requirements.txt, so CI decides.

## New PRs opened 2026-12-07 13:46
#2131 `5ab2e190` test/alerts-seed-themselves (3 files, one line each: PHARMACORE_DEMO_DATA on, because the flag lives in conftest.py which unittest does not load; measured 9 tests OK, was 2 tests + 3 errors). #2132 `d2131704` fix/1024-tables (StockLedgerPage + ExpirationsPage, padding px-2.5 -> px-1.5 below xl, closes #2125 and #2126). #2130 `fc609884` seed pack unittest. #2124 closed as not_planned with the owner's raw-number comment left untouched.
The demo-flag lesson generalises: a test that depends on `backend/tests/conftest.py` only works under pytest. Anything that must also pass under `unittest discover` has to set its own env.

## main is GREEN on 2557dcc1 and the queue can move (2026-12-07 13:48)
Run `47810664038` completed success: 29 jobs, 0 failed, 0 running. The three that had failed in `47805294483` are all success on the new sha: `backend tests (py3.13 shard 1/3)`, `backend tests (py3.12 shard 2/4)`, `postgres suite (shard 6/8)`.
Queue heads: #2101 `6fb0c4f9` (VAT + #2123 link, 16/16 local, CI run 47813308623) · #2136 `2bddf638` (VAT standalone returns, cleaned) · #2134 `1c3ed25b` (shift close tax, cut from #2101) · #2135 `69eed820` (SaleReturn.tax_amount + migration) · #2110 `16c76b79` · #2112 `928ed2fe` · #2113 `d88489bf` · #2114 `146b2874` · #2115 `6493e27c` · #2116 `0ee5ebf1` · #2118 `74dc8924` · #2119 `2ade9adf` · #2120 `b74d9b9b` · #2127 `b13cf4f4` (installer-unsigned) · #2130 `fc609884` · #2131 `5ab2e190` · #2132 `d2131704` · #2046 `d802736c`.

## Migration map measured from the PR file contents (2026-12-07 13:50)
main head = `0085_line_tax_treatment`, single head. Open PRs claiming a migration: #1644 `0086_identity_sequences` (down 0084) · #1653 `0084_identity_sequences` (down 0083, number already used on main) · #1744 `0090_return_customer` (0084) · #1751 `0087_barcode_kind` (0084) · #1753 `0088_eta_branch_identity` (0084) · #1788 `0089_stock_movement_written_off_value` (0084) · #1937 `0086_unknown_medicine_cost` (0085) · #1970 `0086_stock_count_adjustment_type` (0085) · #2033 `0092_claim_settlement_void` (0085) · #2034 `0091_packaging_confirmed` (0085) · #2042 `0093_customer_payment_alloc` (0085) · #2084 `0086_expense_input_vat` (0085). Four claim 0086. Agreed order: #2101 (no migration) -> #2084 alone as 0086 -> #2033 -> #2034 -> #2042 -> the #2074 tax column patch last, each renumbering at rebase with its own single-head proof. #2033 also touches `error_codes.py`, so it must follow #2101. Parent's rules: prove an old PR's work is not already on main before rebasing it (close as superseded instead), and report any migration PR untouched for over a week instead of repairing it.

## A lane that pushes to an already-merged PR loses the work (2026-12-07 13:52)
#2086 merged at 10:57Z as `4dea4050`, then the lane kept pushing `77aa6375` and `3b2abc58` to the same branch. Those commits were on `origin/feat/2077-vat-return-screen` and in no open PR, so the fix (report_extras_service refund treatment, the panel's closing/refund-gap warnings, test_vat_return_buckets) was invisible to the queue. #2136 now carries it as `2bddf638`, rebuilt from main with only the four files, so it no longer needs to follow #2101. Before trusting a head, check that an OPEN PR points at it.
`test_supplier_return_vat` is 10/10 OK on `2557dcc1`; the "fails in setup on main" claim in #2136 does not reproduce on current main.

## The root cause of the "empty database" test failures: conftest is pytest-only (2026-12-07 13:53)
`backend/tests/conftest.py:32` sets `PHARMACORE_DEMO_DATA=1` with `setdefault`, and conftest loads under pytest only. Any `python -m unittest` run sees an empty database and `Branch` comes back None. Third case of the family today, after `test_seed_pack_sizes` and the three alert files: a test that leans on conftest must set its own flag, or it silently runs against nothing.
#2136 is FROZEN until the taxable-base fix lands in it (a refunded invoice staying in `taxable_sales` while `refunded_sales` is not subtracted; measured 31,257.65 against 800 not deducted). That figure is filed with the tax authority, so it is a launch blocker and merges in the same PR. A comment on #2136 tells the lane the head moved to `2bddf638` and not to build on `3b2abc58`.

## New-file rule for every patch I turn into a PR (parent, 14:25)

`git diff` does not include untracked new files. A lane that writes a new test and sends `git diff` ships a PR with
no guard in it. Three patches today (v8-v10) were missing their tests this way.

1. Before diffing a patch that has new files: `git add -N`.
2. Count the files in the patch and compare with what the lane said it wrote. State the count in the PR body
   ("7 files: 5 modified + 2 new").
3. Reviewing a PR that claims a test/guard but lists no new file: red flag, ask before merging.
4. After opening a PR, verify with the API: `GET /pulls/<n>/files` - the claimed new files must be there.

## Any head I report is read from the PR, never from my push (2026-12-07 17:36)
`git push` to a branch name that no open PR points at creates a branch nobody is reviewing: #2212's PR head is `fix/seed-tax-treatment`, and two commits went to a new `fix/seed-tax-treatment-fix` instead, so the head I reported (`40c86bb3`) was not on the PR at all. Before naming a head: `GET /pulls/<n>` and read `head.sha` + `head.ref`. A push is not evidence that the PR moved.

## A merged PR is `state` + the commit on main, never `merge_commit_sha` (2026-12-07 18:01)
GitHub returns a `merge_commit_sha` on OPEN pull requests too (the speculative test-merge commit): #2215 gave `69551ae1`, #2227 `ba6746fd`, #2216 `322e2743`, and none of them is on main. Judging a merge by that field would report #2150 and #2226 as fixed while their PRs are still open. Read `state` (`open`/`closed`/`merged`) and confirm the commit is an ancestor of `origin/main`.

## `alembic heads` before every merge, and a migration's number is set at merge time (2026-12-07 18:07, owner's rule via main)
Two PRs written the same day both point their `down_revision` at main's head, and the moment both land `alembic heads` returns two heads and the drill fails. #2233 (`0088_sale_eta_identity`) and #2240 (`0089_sale_print_record`) both point at `0087_sale_return_tax_amount`. The rule: a migration's revision number and `down_revision` are decided at merge time, one above main's actual head at that moment. Run `python -m alembic heads` immediately before every merge; **two heads means do not merge**. Whichever of the two lands second re-points its `down_revision` at the first, and the `upgrade head -> downgrade -1 -> upgrade head` drill is re-run on a fresh database after the edit. Never hand-edit a migration file and merge it without running the drill.

## The merge count comes from the API, never from the #745 comments (2026-12-07 18:07)
I reported "50 merges today" from my own `Merged #` comments on #745 and "6" from the session, while the real number was 147. The comment ledger is not a merge ledger: #2148 (`d4fee9bb`) is merged and has no #745 comment at all. Count from `GET /search/issues?q=repo:youssef50505/PharmaCore+is:pr+is:merged+merged:>=<today 00:00 EET as Z>` and take `total_count`; the same field discriminates (1312 merged before today, 147 today). When a number goes to the owner, it must be traceable to commits: every row in the list carries a `merge_commit_sha` checked with `git merge-base --is-ancestor <sha> origin/main`.

## `git am` keeps the patch's author: `--reset-author` is mandatory before any push (2026-12-07 18:11, owner's rule via main)
A patch that arrives as a `.patch` file carries its own `From:` line, and `git am` applies it verbatim. The supplier statement patch landed as `Instinct <agent@instinct.local>` on a public repo in the owner's name. Every commit this lane pushes is `Youssef Hassan <youssef50505@users.noreply.github.com>`: after `git am`, run `git commit --amend --no-edit --reset-author` with that `user.name`/`user.email` before pushing, and check `git log -1 --format='%an <%ae>'`. If a wrong-authored commit reaches a PR branch, fix it with a rebase/`--reset-author` and a force push **on the branch, never on main**.

## `cancelled` is not `failure` (2026-12-07 18:34, owner's rule via main)
The tip-guard cancels the heavy jobs of every commit that a newer commit supersedes, so an older main commit shows `cancelled=3` as a matter of course (`bf551fdb`, `87268dc5`-era commits all do). Judging main by that field would call a healthy main red. **Main is red only on `failure`.** The same reading applies to a pull request: `cancelled` is inconclusive, never a pass and never a fail.

## Before calling a PR green, read the jobs that belong to it (2026-12-07 18:34, owner's rule via main)
A head's check-runs include the tip-guard's decisions and skipped jobs, and a green tip says nothing about a branch. Read the PR's own head (`GET /pulls/<n>` `.head.sha`), then that sha's check-runs: every required job either `success`, or `skipped` with the gate's path proof. Zero check-runs, `queued`, `in_progress` and `cancelled` are not results.

## A migration's `down_revision` must point at a revision that exists on the remote (2026-12-07 18:47, owner's rule via main)
Every PR carrying a migration is built before the PR ahead of it lands, so its `down_revision` names an id that is not on the remote yet: `#2154` carries `0090_sale_refunded_at` over `0087_sale_return_tax_amount` while `#2240` will insert `0089` first. Merged as written, `alembic upgrade` dies with `KeyError` on the missing id.

Procedure before every merge that carries a migration, in this order:
1. `git rev-parse origin/main` -> take the sha.
2. `alembic heads` on main **and** on the branch: exactly one line each.
3. If the PR's `down_revision` is not main's head revision id, edit **both**: `down_revision` = the full revision id of main's head, `revision` = the next number with its full name (`0091_...`).
4. `alembic upgrade head` on a clean database: it must succeed.
5. `alembic heads` again: one line.
6. Two heads on the same `down_revision` is a conflict: the PR that landed **second** gets changed, never the first.

Standing order for the current queue: `#2233` -> `0088`, `#2240` -> `0089`, `#2154` -> `0090`, `#2042` -> `0091`. A `down_revision` written as a bare number with no name is refused: the full id or nothing.

## A test red on main stops the queue (2026-12-07 18:48, owner's rule via main)
A test that fails on main after a merge stops the **next** merge until it is fixed: a red main makes every PR behind it red for a reason that is not its own. When the cause is that the merge ahead of it changed the input the test asserts on, the fix changes the **test**, not the product - provided that decision is written in the PR body, the same way a deliberate behaviour change is recorded.

Live instance: `backend/tests/test_vat_report_rate_and_gap.py::VatReportGuards::test_a_whole_invoice_refund_is_a_gap_because_no_return_row_explains_it` is red on main since `a0be3cd5`; `#2202` changed the `refund_gap` input. Reproduced on `f482b559` locally (that one file: 1 failed, 5 passed). The test fix goes to the front of the queue, ahead of #2239 and everything else.

## A green number comes from a run on main, never from a merge ref (2026-12-07 18:54, owner's rule via main)
A green pull request is a statement about that pull request's merge ref, built on the base it had when the run started. It is not a statement about main. Any green I report for main must come from a completed run whose head is a commit on main: `GET /actions/workflows/432715633/runs?branch=main` for ci.yml, or the `main-validation` workflow once it lands. Name the sha and the conclusion.

Why it matters: every CI run on main between `02c735f4` (16:15Z) and `f482b559` on 2026-12-07 was cancelled by the tip guard or left queued with zero jobs, so no run produced a verdict on main while six pull requests were merged past a test that had gone red there (`test_vat_report_rate_and_gap.py`, red since `a0be3cd5`).

## The merge window (2026-12-07 18:54, owner's rule via main)
Merge in a batch, then stop the queue until `main-validation` concludes on the head the queue stopped at. Red there stops the queue until it is fixed. No release is cut on a main head that has no completed green validation run.

## A run is reported with its skip count and the reason (2026-12-07 19:18, owner's rule via main)
A green line that hides a skip is a lie by omission: a PostgreSQL-only test that skips locally proves nothing about the database the product runs on. So a run is reported with its skip count and the reason ("47 passed, 2 skipped: PostgreSQL-only"), read with `-rs`; a PR body names the tests that skip locally and run only on CI; and a test that skips locally and runs only in CI is listed in the PR, not buried in conftest.

Live instance: #2212's drill never ran on the area owner's machine - it skips without `PHARMACORE_TEST_PG`, and only CI saw it. "Everything is green locally" was true and incomplete at the same time. Issue #2264 carries the same rule.

## A tax number carries the rate it was measured at (2026-12-07, owner's rule via main)
Any tax measurement written into an issue, a PR body or the register names the shop tax rate that was in force when it was taken. A figure taken at a 0% rate is not a figure: it cannot enter the register, and it cannot be compared with the 14% numbers the register already holds.
Why it matters: on `c3b9b564` the demo seeded `tax_rate = 0`, so a `shop`-treated unit sold for 68.00 recorded `tax_amount 0.00` and `change_amount 9.52` on a 77.52 payment. Read without the rate, that zero looks like a lost treatment or a withheld tax; it was neither. The demo rate is now 14 (`#2165`), and `backend/tests/test_seed_writes_the_shop_tax_rate.py` pins it so it cannot drift back.
