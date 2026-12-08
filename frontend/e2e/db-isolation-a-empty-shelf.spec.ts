import { expect, test } from './fixtures';
import type { APIRequestContext } from './fixtures';

// #2333: every spec used to run against one shared database file, so a spec that sold the last box of a medicine
// or left a shift open decided what the next spec saw. POS-UI-02 could not put 2 boxes in the cart because an
// earlier spec had emptied the shelf, and the shared cashier flow got 400 from POST /api/shifts/open because an
// earlier spec had left a shift open.
//
// This file and db-isolation-b-a-shift-is-open.spec.ts are the pair that proves the fix, and neither of them
// assumes which of the two runs first. Both open by asserting the demo seed is exactly as seeded, then dirty the
// database in one of the two ways that used to break the next spec. Whichever file runs second is the proof: with
// the per-file reset in ./fixtures.ts it still sees the seed, and without it, it sees the other file's leftovers.

// The demo shelf for Panadol Extra: 42 boxes, from the seed's own batches (seed.py; the demo's history is drawn
// from random.Random(42), so the figure is the same on every run).
const SEEDED_PANADOL_BOXES = 42;

async function owner(request: APIRequestContext) {
  const login = await request.post('/api/auth/login', { data: { username: 'admin', password: 'admin123' } });
  expect(login.ok(), 'admin login').toBeTruthy();
  return login.json();
}

async function panadolOnTheShelf(request: APIRequestContext, headers: Record<string, string>, branchId: number) {
  // the till's own list: it asks for one branch, so a spec that reads the whole catalogue can measure a shelf
  // the cashier never sees (pos-regressions.spec.ts:130 is the pattern)
  const r = await request.get(`/api/medicines?branch_id=${branchId}&limit=500`, { headers });
  expect(r.ok(), 'the till branch list').toBeTruthy();
  const rows = await r.json();
  const med = (Array.isArray(rows) ? rows : rows.items || []).find((m: any) => m.name_en === 'Panadol Extra');
  expect(med, 'Panadol Extra is in the demo catalogue').toBeTruthy();
  return med;
}

test('a spec that empties a shelf and opens a shift starts from the demo seed', async ({ request }) => {
  const adm = await owner(request);
  const headers = { Authorization: `Bearer ${adm.access_token}` };
  const branchId: number = adm.user.branch_id;

  // 1. the seed this spec expects: the shelf POS-UI-02 draws from, and a drawer it can open
  const seeded = await panadolOnTheShelf(request, headers, branchId);
  expect(seeded.available_quantity, 'the demo shelf for Panadol Extra').toBe(SEEDED_PANADOL_BOXES);
  const shifts = await (await request.get('/api/shifts/current', { headers })).json();
  expect(shifts.shift, 'no shift is open in the seed').toBeFalsy();

  // 2. dirty the database the two ways the next spec used to inherit
  const open = await request.post('/api/shifts/open', {
    headers,
    data: { branch_id: branchId, opening_cash: 500, member_ids: [adm.user.id] },
  });
  expect(open.ok(), 'shift open: ' + (await open.text())).toBeTruthy();

  const sale = await request.post('/api/sales', {
    headers: { ...headers, 'Idempotency-Key': `iso-a-${Date.now()}` },
    data: {
      branch_id: branchId,
      items: [{ medicine_id: seeded.id, quantity: seeded.available_quantity, unit: 'box', unit_price: seeded.selling_price, discount_amount: 0 }],
      discount_amount: 0,
      payment_method: 'cash',
      amount_paid: Math.round(seeded.available_quantity * seeded.selling_price * 100) / 100,
    },
  });
  expect(sale.ok(), 'sale of the whole shelf: ' + (await sale.text())).toBeTruthy();

  // 3. the dirt is real, and it is exactly what failed the next spec: an empty shelf and a drawer that refuses
  //    a second shift
  expect((await panadolOnTheShelf(request, headers, branchId)).available_quantity, 'the shelf this spec emptied').toBe(0);
  const again = await request.post('/api/shifts/open', {
    headers,
    data: { branch_id: branchId, opening_cash: 500, member_ids: [adm.user.id] },
  });
  expect(again.status(), 'a second shift on the same drawer is refused').toBe(400);
});
