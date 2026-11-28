# Review: medicines, inventory, batches, expirations, suppliers, purchases

Slice: `routers/core.py` (medicines part), `routers/operations.py` (inventory, expirations, suppliers, purchases),
`services.py` (serialize_medicine, FEFO, unit helpers). Status: reviewed = read line by line. PR = fix merged.
Left = reason given. The sales part of core.py and customers in operations.py belong to other slices.

| Area / function | Reviewed | Findings | Fixed / left |
|---|---|---|---|
| core.py medicines (list, get, create, update, batches, image, barcode, history, export, import) | yes | `date.today()`/`datetime.now()` on UTC server; `update_medicine` writes raw float prices, name/barcode not stripped; `lookup_medicine_by_barcode` returns inactive medicines; `add_medicine_batch` does not validate branch or supplier; image data URL mime not checked against magic bytes; `medicine_history` has no limit or branch scope; `create_medicine` default manufacture date can be after a past expiry; CSV import update path ignores min_stock/category, float parsing | clock: fixed (#484, #494). Blank/space-only name or barcode on create/update refused, update prices rounded with Decimal, manual batch checks branch/supplier exist and refuses a duplicate active batch number: fixed (medicine-writes PR, test_medicine_writes.py). Left: barcode lookup of inactive medicines, image magic bytes, history limit/branch scope, create default manufacture date, CSV import update path |
| `/api/medicines`, `/export/csv`, `/history` cost fields (purchase_price, margin, unit_cost) | yes | visible to assistant (medicines page) | left: owner decision. Pharmacists edit prices on that page, so stripping cost for every non-owner would break their flow |
| operations.py inventory_overview | yes | readable by delivery and assistant; cost value and potential profit visible to every role | fixed (#510): page guard, cost_value and potential_profit owner-only, InventoryPage hides the tiles |
| operations.py adjust_inventory | yes | batch_id given: medicine and branch in the body were ignored (wrong batch could be adjusted); no branch check for staff | fixed (branch-scope PR) |
| operations.py apply_stocktake | yes | unknown batch skipped silently; half-applied count possible | fixed: unknown batch gives 404 before anything is applied (staff branch check came from the auth PR) |
| operations.py list_expirations | yes | readable by delivery and assistant (cost values) | fixed (#510): expirations page guard |
| operations.py handle_expired_batch | yes | no branch check for staff | fixed in the auth PR (e29d6f9) |
| operations.py suppliers list/create/update/deactivate/reactivate | yes | list readable by every role; writes already role-checked, etag on update | list fixed (#510). Rest clean |
| operations.py supplier payments list, statement, price-history | yes | supplier money readable by every role | fixed (#510) |
| operations.py return_to_supplier, returnable_batches, credit notes, record_supplier_payment, payables aging | yes | clean (owner-only, locked, Decimal rounding, balance never below zero) | - |
| operations.py list/create purchase orders | yes | list readable by every role (unit costs); create does not check supplier/branch/medicine ids exist (FK error, no friendly 404) | list fixed (#510). Create validation: left |
| operations.py receive_purchase_order | yes | no branch check for staff; money path itself is correct (Decimal, received value, price change suggestion) | branch check fixed (branch-scope PR) |
| operations.py cancel_purchase_order | yes | no branch check for staff | fixed (branch-scope PR) |
| services.py serialize_medicine, FEFO allocation, tablets helpers, atomic_deduct_batch | yes | clock fixed; logic clean (FOR UPDATE on PG, conditional UPDATE on deduct) | - |

Not done in this pass: a split of the long functions (`inventory_overview`, `receive_purchase_order`, `create_sale`)
into smaller helpers. Behaviour is covered by `test_purchases.py` and `test_inventory*.py`; a refactor PR should go in
after the left findings above.
