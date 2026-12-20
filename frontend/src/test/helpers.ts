import { unitPrice } from '@/modules/pos/lib/posMath';
import type { Unit } from '@/modules/pos/lib/posMath';
import type { MedicineItem } from '@/shared/types';

/** A JSON `Response`, the shape every mocked `fetch` in the component tests returns. */
export const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });

/** The answer `GET /api/sales/line-price` gives when the server charges the catalogue price.
 *  The till prices every line from this call, so a stub that does not answer it leaves the line unpriced. */
export const linePriceAnswer = (
  url: string,
  medicines: { id: number; selling_price: number; strips_per_box?: number; tablets_per_strip?: number }[]
) => {
  const params = new URL(url, 'http://till.local').searchParams;
  const medicineId = Number(params.get('medicine_id'));
  const quantity = Number(params.get('quantity') || 0);
  const unit = params.get('unit') || 'box';
  // The price rule is posMath's, not a second copy of it. A copy here would agree with the till until one of the two
  // was edited, and then every component test that mocks this endpoint would keep passing while the screen priced a
  // line differently - a test that cannot fail.
  const med = (medicines.find((m) => m.id === medicineId) || medicines[0]) as unknown as MedicineItem;
  const price = unitPrice(med, unit as Unit);
  // the answer names the branch it priced for: the till refuses a quote from another branch (#2640)
  const branch = Number(params.get('branch_id'));
  return json(200, { unit_price: price, line_total: Math.round(price * quantity * 100) / 100, branch_id: Number.isFinite(branch) ? branch : 0 });
};
