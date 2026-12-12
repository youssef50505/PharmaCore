"""The money-path mutation table: one entry per small deliberate defect.

Each entry names the function it breaks, the exact source text it replaces, the replacement, and the test files that
are supposed to notice. `run_mutants.py` applies one entry at a time, runs those files, restores the file, and records
killed / survived. A survivor is either a missing assertion or an equivalent mutant; the equivalent ones are listed in
`suppressed.json` with the reason, so the next round does not report them as gaps again.

Adding a mutation: pick a money rule (a clamp, a divisor, a guard, a rounding step), change one thing, and let the
tests speak. Never edit the test to fit the mutation.
"""
M = []


def m(mid, func, path, old, new, tests):
    M.append({"id": mid, "func": func, "path": path, "old": old, "new": new, "tests": tests})


# ---- POS tax ----
m("M1", "cart_tax.cart_tax (discount clamp)", "app/modules/pos/cart_tax.py",
  "    discount = min(money_round(D(invoice_discount)), total_nets)",
  "    discount = money_round(D(invoice_discount))",
  ["test_pos_tax_rate.py", "test_per_line_tax_treatment.py", "test_held_estimate_recomputed.py"])

m("M2", "cart_tax.cart_tax (rate divisor)", "app/modules/pos/cart_tax.py",
  '        tax = money_round(taxable * (D(rate) / Decimal("100")))',
  '        tax = money_round(taxable * (D(rate) / Decimal("1000")))',
  ["test_pos_tax_rate.py", "test_analytics_tax.py"])

m("M3", "cart_tax.cart_tax (treatment flipped)", "app/modules/pos/cart_tax.py",
  '    line_taxes = [money_round(net * (D(rate) if t == "shop" else Decimal("0")) / Decimal("100"))',
  '    line_taxes = [money_round(net * (D(rate) if t != "shop" else Decimal("0")) / Decimal("100"))',
  ["test_per_line_tax_treatment.py", "test_exempt_line_declares_its_tax_subtype.py"])

m("M4", "cart_tax.allocate_by_weight (zero weight)", "app/modules/pos/cart_tax.py",
  "    positive = [i for i, w in enumerate(weights) if D(w) > 0]",
  "    positive = [i for i, w in enumerate(weights) if D(w) >= 0]",
  ["test_per_line_tax_treatment.py", "test_pos_tax_rate.py"])

# ---- discount caps / credit limit ----
m("M5", "counter_refusals.enforce_discount_caps (cashier edge)", "app/modules/pos/counter_refusals.py",
  '        if (manual / gross) > Decimal("0.10"):',
  '        if (manual / gross) >= Decimal("0.10"):',
  ["test_discount_cap_api.py", "test_hold_refuses_what_the_sale_would_refuse.py"])

m("M6", "counter_refusals.enforce_discount_caps (pharmacist cap)", "app/modules/pos/counter_refusals.py",
  '        if (manual / gross) > Decimal("0.20"):',
  '        if (manual / gross) > Decimal("0.30"):',
  ["test_discount_cap_api.py", "test_discount_cap_retry.py"])

m("M7", "counter_refusals.enforce_discount_caps (above invoice)", "app/modules/pos/counter_refusals.py",
  "    if manual + Decimal(loyalty_discount or 0) > gross:",
  "    if manual + Decimal(loyalty_discount or 0) > gross * 2:",
  ["test_discount_cap_api.py", "test_credit_loyalty.py"])

m("M8", "counter_refusals.refuse_over_credit_limit (edge)", "app/modules/pos/counter_refusals.py",
  "    if D(customer.debt_balance) + unpaid > D(customer.credit_limit):",
  "    if D(customer.debt_balance) + unpaid >= D(customer.credit_limit):",
  ["test_customer_credit_limit.py", "test_function_gaps_customer_credit.py"])

m("M9", "counter_refusals.enforce_discount_caps (cashier guard removed)", "app/modules/pos/counter_refusals.py",
  '    if "cashier" in effective_roles(user) and gross > Decimal("0"):',
  "    if False:",
  ["test_discount_cap_api.py", "test_hold_refuses_what_the_sale_would_refuse.py"])

# ---- money helpers ----
m("M10", "values.money_round (rounding mode)", "app/shared/values.py",
  "    return D(val).quantize(TWOPLACES, rounding=ROUND_HALF_UP)",
  "    return D(val).quantize(TWOPLACES, rounding=ROUND_DOWN)",
  ["test_money_helper_units.py", "test_money_float.py", "test_money_numeric.py"])

m("M11", "values.refund_tax_share_amount (zero total)", "app/shared/values.py",
  "    if total <= 0:\n        return Decimal(\"0\")\n    return D(sale_tax) * D(refund_amount) / total",
  "    if total < 0:\n        return Decimal(\"0\")\n    return D(sale_tax) * D(refund_amount) / total",
  ["test_posted_refund_keeps_its_vat.py", "test_legacy_zero_tax_rate.py"])

m("M12", "values.allocate_money (remainder piastres)", "app/shared/values.py",
  "        for i in order[:left]:\n            shares[i] += 1",
  "        for i in order[:0]:\n            shares[i] += 1",
  ["test_allocate_money_share.py", "test_money_helper_units.py"])

m("M13", "values.money_float (-0.0 leak)", "app/shared/values.py",
  "    return 0.0 if f == 0 else f",
  "    return f",
  ["test_money_float.py", "test_money_decimal_wire_2543.py"])

# ---- insurance ----
m("M14", "insurance_service.company_part_of_return (full-return edge)", "app/modules/pos/insurance_service.py",
  "    if after >= D(sale.total_amount):",
  "    if after > D(sale.total_amount):",
  ["test_insurance_edges.py", "test_insurance_reversal_credit.py"])

m("M15", "insurance_service.company_part_of_return (cap at refund)", "app/modules/pos/insurance_service.py",
  '    return max(Decimal("0"), min(target - D(claim.reversed_amount), refund_total))',
  '    return max(Decimal("0"), target - D(claim.reversed_amount))',
  ["test_insurance_edges.py", "test_insured_standalone_return_1979.py"])

m("M16", "returns_service._medicine_tax_rate (exempt charged)", "app/modules/pos/returns_service.py",
  '    if (getattr(med, "tax_treatment", None) or "shop") != "shop":\n        return Decimal("0")',
  "    if False:\n        return Decimal(\"0\")",
  ["test_exempt_line_return_and_slip.py", "test_per_line_tax_treatment.py"])

# ---- returns ----
m("M17", "returns_service._paid_share_of_line (paid share)", "app/modules/pos/returns_service.py",
  '    return money_round(total * weights.get(it.id, Decimal("0")) / lines_sum)',
  '    return money_round(weights.get(it.id, Decimal("0")))',
  ["test_returns_accounting.py", "test_mixed_bill_return_split_1939.py", "test_credit_refund_split.py"])

m("M18", "returns_service._paid_share_for_quantity (full-line edge)", "app/modules/pos/returns_service.py",
  "    if line_tabs <= 0 or tablets >= line_tabs:",
  "    if line_tabs <= 0 or tablets > line_tabs:",
  ["test_returns_accounting.py", "test_return_rounding_properties.py"])

m("M19", "returns_service._return_debt_part (cap at refund)", "app/modules/pos/returns_service.py",
  '    return min(refund_total, max(Decimal("0"), open_debt - alloc))',
  '    return max(Decimal("0"), open_debt - alloc)',
  ["test_credit_return_ledger_reconciles.py", "test_credit_refund_split.py"])

m("M20", "returns_service._settle_against_balance (min->max)", "app/modules/pos/returns_service.py",
  '    return money_round(min(total, max(Decimal("0"), D(customer.debt_balance))))',
  '    return money_round(max(total, max(Decimal("0"), D(customer.debt_balance))))',
  ["test_credit_paid_then_returned.py", "test_customer_account.py"])

m("M21", "returns_service._limit_for_owner (whole return value)", "app/modules/pos/returns_service.py",
  "    if refund_value > threshold or cash_out > threshold:",
  "    if cash_out > threshold:",
  ["test_return_limit_covers_the_whole_return_2041.py", "test_return_limit_on_invoice_route.py"])

# ---- shift / drawer ----
m("M22", "shift_read_model.refund_cash_out (split sale)", "app/modules/pos/shift_read_model.py",
  "    if is_split(sale):\n        return max(Decimal(\"0\"), split_cash_in(sale))",
  "    if is_split(sale):\n        return D(sale.total_amount)",
  ["test_split_refund_rails.py", "test_credit_refund_split.py"])

m("M23", "shift_read_model.credit_debt_part (prior refunds)", "app/modules/pos/shift_read_model.py",
  '    return max(Decimal("0"), min(D(refund_amount), unpaid - D(prior_refunds)))',
  '    return max(Decimal("0"), min(D(refund_amount), unpaid))',
  ["test_credit_sale_return_split.py", "test_many_partial_returns_reconcile.py"])

m("M24", "shift_read_model.split_return_rails (rounding rest)", "app/modules/pos/shift_read_model.py",
  "        out[max(legs, key=lambda m: legs[m])] += x - sum(out.values(), Decimal(\"0\"))",
  "        pass",
  ["test_split_refund_rails.py", "test_closing_returns_by_rail.py"])

m("M25", "shift_read_model.return_cash_part (company share)", "app/modules/pos/shift_read_model.py",
  "        return D(ret.refund_amount) - D(ret.company_part or 0) - D(ret.debt_part or 0)",
  "        return D(ret.refund_amount) - D(ret.debt_part or 0)",
  ["test_closing_returns_by_rail.py", "test_insurance_reversal_credit.py"])

m("M26", "daily_closing_service._return_rails (net of shares)", "app/modules/pos/daily_closing_service.py",
  "    amount = D(ret.refund_amount) - D(ret.company_part or 0) - D(ret.debt_part or 0)",
  "    amount = D(ret.refund_amount)",
  ["test_daily_closing_cash_tieout.py", "test_daily_closing_across_rails.py"])

# ---- purchasing / payroll ----
m("M27", "purchases_service.tax_proportion (whole tax per receipt)", "app/modules/purchasing/purchases_service.py",
  "    return money_round(tax * D(part) / whole)",
  "    return money_round(tax)",
  ["test_purchase_tax_value_base.py", "test_po_printed_total_includes_tax.py"])

m("M28", "purchases_service.po_tax_share (base is the order)", "app/modules/purchasing/purchases_service.py",
  "    got = D(received) if received is not None else po_received_value(po, items)",
  "    got = po_order_value(po, items)",
  ["test_purchase_tax_value_base.py", "test_po_printed_total_includes_tax.py"])

m("M29", "statutory.progressive_tax (progression)", "app/modules/hr/statutory.py",
  "            tax += (top - lower) * pct / HUNDRED",
  "            tax += top * pct / HUNDRED",
  ["test_payroll.py", "test_payroll_edge_cases.py"])

m("M30", "statutory.statutory_deductions (insurance in taxable)", "app/modules/hr/statutory.py",
  '    taxable = max(ZERO, gross - s["tax_exempt"] - ins_emp)',
  '    taxable = max(ZERO, gross - s["tax_exempt"])',
  ["test_payroll.py", "test_payroll_edge_cases.py"])

# ---- inventory / pack / held / sale ----
m("M31", "count_service._line_row (loose variance value)", "app/modules/inventory/count_service.py",
  '        row["variance_value"] = round((variance + row["variance_loose"] / pack) * float(b.purchase_price or 0), 2)',
  '        row["variance_value"] = round(variance * float(b.purchase_price or 0), 2)',
  ["test_count_loose_tablets.py"])

m("M32", "transit_value.in_transit_stock (tablet lines)", "app/modules/inventory/transit_value.py",
  '            boxes = D(ln.quantity) if (t.unit or "box") == "box" else D(ln.quantity) / D(pack or 1)\n            units += boxes',
  '            boxes = D(ln.quantity)\n            units += boxes',
  ["test_in_transit_valuation_2516.py"])

m("M33", "held_service._estimate_stale (invoice discount)", "app/modules/pos/held_service.py",
  '    invoice_discount = min(money_round(D(payload.get("discount_amount") or 0)), net)',
  '    invoice_discount = Decimal("0")',
  ["test_held_estimate_recomputed.py", "test_held_invoice_prices_like_the_sale_2502.py"])

m("M34", "pack_cost.unit_cost_share (pack fraction)", "app/shared/pack_cost.py",
  "    return D(line_cost) * D(unit_s) / D(line_size)",
  "    return D(line_cost)",
  ["test_pack_cost_characterization.py", "test_refund_cost_without_batch.py"])

m("M35", "sales_service.create_sale (change clamp)", "app/modules/pos/sales_service.py",
  '        change_amount = max(Decimal("0"), money_round(paid_dec - amount_due))',
  '        change_amount = money_round(paid_dec - amount_due)',
  ["test_pos_overpay_non_cash.py", "test_split_payments.py"])

m("M36", "sales_service.create_sale (credit limit guard)", "app/modules/pos/sales_service.py",
  '        if payload.payment_method == "credit":\n            refuse_over_credit_limit(customer, total_amount - paid_dec)',
  "        if False:\n            refuse_over_credit_limit(customer, total_amount - paid_dec)",
  ["test_customer_credit_limit.py"])

m("M37", "stock_service.valuation_summary (loose boxes)", "app/modules/inventory/stock_service.py",
  "    loose_boxes = MedicineBatch.loose_units * 1.0 / tpb",
  "    loose_boxes = MedicineBatch.loose_units * 0.0 / tpb",
  ["test_loose_valuation.py"])

m("M38", "sales_service.create_sale (wallet fee base)", "app/modules/pos/sales_service.py",
  "                fee_base = min(wallet_legs, max(Decimal(\"0\"), (total_amount - insurer_share) - other_own))",
  "                fee_base = total_amount - insurer_share",
  ["test_split_payments.py", "test_pos_overpay_non_cash.py"])
