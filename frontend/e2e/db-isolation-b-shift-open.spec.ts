import { expect, test } from './fixtures';
import type { APIRequestContext } from './fixtures';

// #2333: the other half of the pair with db-isolation-a-empty-shelf.spec.ts. Read that file first for the whole
// story; the short version is that both files assert the demo seed when they start and then leave the database
// dirty, so whichever of the two runs second is the proof that a spec no longer inherits the one before it.
//
// This one dirties the database the way the shared cashier flow was broken: a shift is already open, so
// POST /api/shifts/open answers 400 and the flow never starts.

const SEEDED_PANADOL_BOXES = 42;

async function owner(request: APIRequestContext) {
  const login = await request.post('/api/auth/login', { data: { username: 'admin', password: 'admin123' } });
  expect(login.ok(), 'admin login').toBeTruthy();
  return login.json();
}

async function panadolOnTheShelf(request: APIRequestContext, headers: Record<string, string>, branchId: number) {
  const r = await request.get(`/api/medicines?branch_id=${branchId}&limit=500`, { headers });
  expect(r.ok(), 'the till branch list').toBeTruthy();
  const rows = await r.json();
  const med = (Array.isArray(rows) ? rows : rows.items || []).find((m: any) => m.name_en === 'Panadol Extra');
  expect(med, 'Panadol Extra is in the demo catalogue').toBeTruthy();
  return med;
}

test('a spec that leaves a shift open starts from the demo seed', async ({ request }) => {
  const adm = await owner(request);
  const headers = { Authorization: `Bearer ${adm.access_token}` };
  const branchId: number = adm.user.branch_id;

  // 1. the seed this spec expects
  const seeded = await panadolOnTheShelf(request, headers, branchId);
  expect(seeded.available_quantity, 'the demo shelf for Panadol Extra').toBe(SEEDED_PANADOL_BOXES);
  const shifts = await (await request.get('/api/shifts/current', { headers })).json();
  expect(shifts.shift, 'no shift is open in the seed').toBeFalsy();

  // 2. leave a shift open, and sell one box so the shelf is not the seeded one either
  const open = await request.post('/api/shifts/open', {
    headers,
    data: { branch_id: branchId, opening_cash: 500, member_ids: [adm.user.id] },
  });
  expect(open.ok(), 'shift open: ' + (await open.text())).toBeTruthy();
  const sale = await request.post('/api/sales', {
    headers: { ...headers, 'Idempotency-Key': `iso-b-${Date.now()}` },
    data: {
      branch_id: branchId,
      items: [{ medicine_id: seeded.id, quantity: 1, unit: 'box', unit_price: seeded.selling_price, discount_amount: 0 }],
      discount_amount: 0,
      payment_method: 'cash',
      amount_paid: seeded.selling_price,
    },
  });
  expect(sale.ok(), 'sale: ' + (await sale.text())).toBeTruthy();

  // 3. the dirt is real: the drawer is taken, which is what made the shared cashier flow fail at its first call
  const again = await request.post('/api/shifts/open', {
    headers,
    data: { branch_id: branchId, opening_cash: 500, member_ids: [adm.user.id] },
  });
  expect(again.status(), 'a second shift on the same drawer is refused').toBe(400);
  expect((await panadolOnTheShelf(request, headers, branchId)).available_quantity, 'the shelf this spec drew from').toBe(SEEDED_PANADOL_BOXES - 1);
});
