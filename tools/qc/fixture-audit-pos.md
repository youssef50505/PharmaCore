# The fixture audit, POS lane (shifts, customers, sales)

Same question as `fixture-audit-method.md`, applied to the till: does a POS component test hand the screen a
response shape the server never sends, while the screen reads the missing field?

**What this lane added to the method.** The method binds a captured body to its endpoint with the last test-file
frame in the stack. Here the recorder hooks `vi.stubGlobal('fetch', ...)` instead: the URL arrives with the body,
so nothing is inferred. That removes the whole class of binding errors behind reasons 1-3.

## Run it

```bash
# 1) record what the tests hand back, with the URL and the method (run from frontend/)
cd frontend
QC_LOG=/tmp/qc/capture.jsonl npx vitest run src/modules/pos src/modules/customers src/modules/shifts \
  --config ../tools/qc/qc.vitest.config.ts --reporter=dot --silent=true

# 2) ask a real seeded server for the shapes (run from the repository root)
cd ..
python tools/qc/pos_shape_probe.py --requests tools/qc/pos-shape-requests.json --out /tmp/qc/shapes.json

# 3) compare: fixture keys the server does not send, and a screen that reads them
python tools/qc/fixture-audit-pos.py --capture /tmp/qc/capture.jsonl --shapes /tmp/qc/shapes.json \
  --frontend-src frontend/src --out /tmp/qc/verdicts.json
```

`qc.vitest.config.ts` lives in `tools/qc/` but is loaded from `frontend/`, so it imports nothing and builds every
path from its own URL: `root` and the `@` alias point at `frontend/` and `frontend/src`, and the setup files are
`frontend/src/test/setup.ts` plus `qc-capture.ts` beside the config. A relative path would resolve against the
wrong root and the recorder would quietly never load.

## What the POS lane measured (2026-12-07)

81 test files, 323 tests, 1690 recorded bodies (every one with its URL, method, body and test file), 45
endpoint+method pairs, 44 of them measured on a running server. **No confirmed case.** Every mechanical candidate died on one of the method's own reasons:

- conditional keys the first measurement did not trigger: `pending`/`total` only above the owner's approval
  limit (268.00 against a 200.00 limit), `float_notice` only when the drawer opens at a different amount than
  it was counted at, `reopened_by` only on a reopened shift, `lines` on a statement only when the customer has
  a movement;
- an empty seed list: insurance companies, return approval requests, cash-out requests;
- name collisions where the screen reads the field from a different object: `price` (a local return line),
  `branch_id` (the signed-in user), `code` (the error envelope), `total_orders`/`total_spent` (a row of the
  customer list), `address`/`phone` (the customer, in a policies response).

`POST /api/shifts/{id}/handover` needs the drawer to differ and a `difference_reason`; it was measured after
that. Mutation endpoints whose shape depends on ids a static request cannot know (`/api/sales/{id}/returns`,
`/api/customers/{id}/statement`, the held-invoice resume) need a scripted sequence, which is how the numbers
above were produced.
