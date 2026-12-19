"""Decides what a file would do. Reads snapshots, never the database, never writes."""
import datetime as dt
from dataclasses import dataclass, field
from typing import Optional

from decimal import Decimal
from app.modules.catalog.importing import normalize as N
from app.modules.catalog.importing.dedupe import Candidate, merge_rows
from app.modules.catalog.importing.matching import MedicineIndex, MedSnap
from app.modules.catalog.price_change_guard import change_pct
from app.modules.catalog.importing.prices import PriceChange, ZERO, is_large, plan_price_change
from app.modules.catalog.importing.schema import ImportOptions
from app.modules.catalog.importing.validation import CleanRow, Issue

# Stored defaults count as "blank": a pharmacist never typed them, so the catalog may replace them.
_BLANK_LIKE = {
    "category": {"", "general"},
    "storage_requirements": {"", "room temp (<25°c)", "room temperature (15-25°c)"},
    "dosage_form": {""},
}
_TEXT_MASTER = ("name_en", "name_ar", "brand_name", "active_ingredient", "category", "manufacturer", "dosage_form",
                "strength", "package_size", "storage_requirements")


@dataclass
class PlanItem:
    action: str                       # create | update | unchanged | conflict | error | unmatched | held
    lines: list
    label: str
    medicine_id: Optional[int] = None
    data: dict = field(default_factory=dict)        # create: the full new record
    changes: dict = field(default_factory=dict)     # update: field -> (old, new)
    price: Optional[PriceChange] = None
    effective_date: Optional[dt.date] = None
    via: str = ""
    issues: list = field(default_factory=list)
    reason: str = ""
    held_price: str = ""              # a price change that waits for the owner's confirmation
    lots: list = field(default_factory=list)        # opening stock to write: [{quantity, expiry_date, batch_number}]
    conflict_fields: list = field(default_factory=list)  # [{"field", "values"}]: a conflict as data, for the screen

    def as_dict(self) -> dict:
        d = {"action": self.action, "lines": self.lines, "label": self.label, "issues": [i.as_dict() for i in self.issues]}
        if self.medicine_id:
            d["medicine_id"] = self.medicine_id
        if self.reason:
            d["reason"] = self.reason
        if self.conflict_fields:
            d["conflict_fields"] = self.conflict_fields
        if self.held_price:
            d["held_price"] = self.held_price
        if self.lots:
            d["opening_stock"] = {"units": sum(l["quantity"] for l in self.lots), "lots": len(self.lots)}
        if self.via:
            d["matched_by"] = self.via
        if self.changes:
            d["changes"] = {k: [_s(a), _s(b)] for k, (a, b) in self.changes.items()}
        if self.price:
            p = self.price
            d["price"] = {"old_official": _s(p.old_official), "new_official": _s(p.new_official), "old_selling": _s(p.old_selling),
                          "new_selling": _s(p.new_selling), "change_pct": _s(p.pct), "selling_rule": p.selling_rule}
        return d


def _s(v):
    return None if v is None else (str(v) if isinstance(v, (Decimal, dt.date)) else v)


@dataclass
class Plan:
    kind: str
    items: list = field(default_factory=list)
    # the import's own answer to "may a price move past the limit": the planner already refused every large move the
    # caller did not approve, so execution passes the same answer to the one guarded writer instead of deciding again
    approved: bool = False
    # the import's own answer to "may a price move past the limit": the planner already refused every large move the
    # caller did not approve, so execution passes the same answer to the one guarded writer instead of deciding again
    approved: bool = False
    new_id_counter: int = 0
    already_applied: Optional[dict] = None   # set when this exact file was applied before and the plan adds opening stock

    def counts(self) -> dict:
        c: dict[str, int] = {}
        for it in self.items:
            c[it.action] = c.get(it.action, 0) + 1
        return c


def _blank(field_name: str, value) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip().lower() in _BLANK_LIKE.get(field_name, {""})
    return False


def _snap_value(m: MedSnap, f: str):
    return getattr(m, f)


def _master_changes(m: MedSnap, d: dict, options: ImportOptions) -> dict:
    ch: dict = {}
    for f in _TEXT_MASTER:
        if f not in d:
            continue
        old, new = _snap_value(m, f), d[f]
        if old == new:
            continue
        copied_ar = f == "name_ar" and old == m.name_en and new != old
        if _blank(f, old) or copied_ar or (options.overwrite and old != new):
            ch[f] = (old, new)
    for f in ("strips_per_box", "tablets_per_strip"):
        if f in d:
            old, new = _snap_value(m, f), d[f]
            if old != new and (old in (None, 1) or options.overwrite):
                ch[f] = (old, new)
    if "requires_prescription" in d:
        old, new = m.requires_prescription, d["requires_prescription"]
        if old != new and (new is True or options.overwrite):
            ch["requires_prescription"] = (old, new)
    if d.get("gtin") and not m.gtin_effective:
        ch["gtin"] = (None, d["gtin"])
    if d.get("egs_code") and not m.egs_code:
        ch["egs_code"] = ("", d["egs_code"])
    if options.overwrite:
        for f in ("purchase_price", "selling_price"):
            if f in d and Decimal(str(_snap_value(m, f) or 0)) != d[f]:
                ch[f] = (_snap_value(m, f), d[f])
        if "min_stock" in d and m.min_stock != d["min_stock"]:
            ch["min_stock"] = (m.min_stock, d["min_stock"])
    return ch


def _price_for_update(m: MedSnap, d: dict, options: ImportOptions, item: PlanItem):
    new_official = d.get("official_price")
    if new_official is None:
        # A row that carries only a selling price is still a price move. It used to fall through to the plain change
        # list, and the executor wrote it with no limit and no history row: a pharmacist imported 68.00 -> 320.00
        # (+370.6%) and the plan said `issues: []` (#2383). A price may only move where the guard can see it, so plan
        # it here like any other price row.
        if not (options.overwrite and "selling_price" in d):
            return
        old_selling = Decimal(str(_snap_value(m, "selling_price") or 0))
        new_selling = Decimal(str(d["selling_price"]))
        if new_selling == old_selling:
            return
        item.changes.pop("selling_price", None)
        official = None if m.official_price is None else Decimal(str(m.official_price))
        _hold_or_plan(PriceChange(official, official, old_selling, new_selling, None, "file", selling_only=True),
                      options, item)
        return
    ch = plan_price_change(m.official_price, Decimal(str(m.selling_price or 0)), new_official)
    # An explicit selling price in an "overwrite" run wins over the follow rule, but never above the official price.
    if options.overwrite and "selling_price" in d:
        sp = min(d["selling_price"], new_official)
        ch.new_selling, ch.selling_rule = sp, "file"
        item.changes.pop("selling_price", None)
    if not ch.official_changed and not ch.selling_changed:
        return
    _hold_or_plan(ch, options, item)


def _hold_or_plan(ch: PriceChange, options: ImportOptions, item: PlanItem) -> None:
    """The one place that decides whether a price row is held. Both the official row and the selling-only row land here.

    Both numbers are measured, and one issue carries whichever of them is over the limit. The official move says
    nothing about the shelf price: QC measured official 100 -> 105 (+5%) with selling 100 -> 20 (-80%) passing as
    "large change: no", because is_large reads the official percentage alone.
    """
    over = []
    if ch.pct is not None and abs(ch.pct) > options.max_price_change_pct:
        over.append(f"official {ch.old_official} to {ch.new_official} ({ch.pct:.1f}%)")
    selling_pct = change_pct(ch.old_selling, ch.new_selling) if ch.selling_changed else None
    if selling_pct is not None and abs(selling_pct) > options.max_price_change_pct:
        over.append(f"selling {ch.old_selling} to {ch.new_selling} ({selling_pct:.1f}%)")
    if over and not options.allow_large_price_changes:
        field_name = "selling_price" if len(over) == 1 and selling_pct is not None and abs(selling_pct) > options.max_price_change_pct else "official_price"
        item.issues.append(Issue("large_price_change", field_name,
                                 f"Price moves above the {options.max_price_change_pct}% limit: {'; '.join(over)}. Held. Re-run with 'allow large changes' after checking.", "warning"))
        item.held_price = f"Price change above the {options.max_price_change_pct}% safety limit: {'; '.join(over)}."
        return
    item.price = ch


def _merge_lots(lots: list) -> list:
    """Rows of one product with the same batch number and expiry are one lot: quantities add up."""
    out: dict = {}
    for l in lots:
        # the same key on both sides: a batch number and an expiry, or an unnamed lot of that expiry
        k = ((l["batch_number"] or "").lower(), l["expiry_date"])
        if k in out:
            out[k]["quantity"] += l["quantity"]
        else:
            out[k] = dict(l)
    return list(out.values())


def plan_catalog(rows: list[CleanRow], existing: list[MedSnap], options: ImportOptions) -> Plan:
    index = MedicineIndex(existing)
    plan = Plan("catalog")
    plan.approved = options.allow_large_price_changes
    plan.approved = options.allow_large_price_changes
    next_id = -1
    good = [r for r in rows if r.ok]
    for r in rows:
        if not r.ok:
            plan.items.append(PlanItem("error", [r.line], r.label(), issues=r.issues, reason="; ".join(i.message for i in r.errors)))
    for cand in merge_rows(good):
        if cand.conflict:
            plan.items.append(PlanItem("conflict", cand.lines, cand.label(), issues=cand.issues, reason=cand.conflict,
                                       conflict_fields=cand.conflict_fields))
            continue
        d = cand.data
        match = index.find(d)
        if match.status == "conflict":
            plan.items.append(PlanItem("conflict", cand.lines, cand.label(), issues=cand.issues, reason=match.reason))
            continue
        if match.status == "match":
            plan.items.append(_update_item(cand, d, match, options))
            continue
        item, new_snap = _create_item(cand, d, index, options, next_id)
        plan.items.append(item)
        if new_snap is not None:
            index.add_new(new_snap)
            next_id -= 1
    plan.items.sort(key=lambda i: i.lines[0])
    return plan


def _update_item(cand: Candidate, d: dict, match, options: ImportOptions) -> PlanItem:
    """A row that matches a medicine already in the catalog: what would change on it."""
    m = match.medicine
    item = PlanItem("update", cand.lines, cand.label(), medicine_id=m.id, via=match.via, issues=list(cand.issues))
    item.changes = _master_changes(m, d, options)
    _price_for_update(m, d, options, item)
    if cand.lots:
        if options.add_stock_to_existing:
            item.lots = _merge_lots(cand.lots)
        else:
            item.issues.append(Issue("stock_not_added", "quantity",
                                     "This medicine already exists: its quantity was NOT added. Tick 'add stock to existing medicines' to add it as a new batch.", "warning"))
    if item.action == "update" and not item.changes and not item.price and not item.lots:
        item.action, item.reason = ("held", item.held_price) if item.held_price else ("unchanged", "")
    return item


def _create_item(cand: Candidate, d: dict, index: MedicineIndex, options: ImportOptions, next_id: int):
    """A row that matches nothing: the new record, or the error that stops it.

    Returns the item and the snapshot to register in the index, or None for the
    snapshot when the row cannot be created (no barcode and none to be made).
    """
    rec = dict(d)
    item = PlanItem("create", cand.lines, cand.label(), issues=list(cand.issues))
    _copy_the_missing_name(rec, item)
    barcode = _barcode_for_create(rec, cand, index, options, item)
    if barcode is None:
        return item, None
    rec["barcode"] = barcode
    official = _fill_create_prices(rec, item)
    _fill_create_stock(rec, cand, item)
    if official is not None:
        item.price = PriceChange(None, official, ZERO, rec["selling_price"], None, "set")
    snap = MedSnap(id=next_id, name_en=rec.get("name_en", ""), name_ar=rec.get("name_ar", ""), barcode=barcode,
                   gtin=rec.get("gtin", ""), egs_code=rec.get("egs_code", ""), manufacturer=rec.get("manufacturer", ""),
                   strength=rec.get("strength", ""), dosage_form=rec.get("dosage_form", ""), package_size=rec.get("package_size", ""))
    return item, snap


def _copy_the_missing_name(rec: dict, item: PlanItem) -> None:
    for have, miss, lang in (("name_ar", "name_en", "English"), ("name_en", "name_ar", "Arabic")):
        if have in rec and miss not in rec:
            rec[miss] = rec[have]
            item.issues.append(Issue("name_copied", miss, f"No {lang} name: the other name is used for both.", "warning"))


def _barcode_for_create(rec: dict, cand: Candidate, index: MedicineIndex, options: ImportOptions, item: PlanItem):
    """The barcode the new record gets, or None when there is none and none may be made."""
    barcode = rec.get("barcode") or (N.gtin_to_barcode(rec["gtin"]) if rec.get("gtin") else "")
    if barcode:
        return barcode
    if not options.generate_missing_barcodes:
        item.action = "error"
        item.reason = "No barcode or GTIN. Add one, or run with 'generate in-store barcodes'."
        item.issues.append(Issue("missing_barcode", "barcode", item.reason, "error"))
        return None
    pk = N.product_key(rec.get("name_en", ""), rec.get("name_ar", ""), rec.get("strength", ""), rec.get("dosage_form", ""),
                       rec.get("package_size", ""), rec.get("manufacturer", "")) or str(cand.lines[0])
    attempt = 0
    barcode = N.internal_barcode(pk, attempt)
    while barcode in index.barcodes_taken:
        attempt += 1
        barcode = N.internal_barcode(pk, attempt)
    item.issues.append(Issue("barcode_generated", "barcode", f"No barcode: in-store barcode {barcode} generated.", "warning"))
    return barcode


def _fill_create_prices(rec: dict, item: PlanItem):
    """Selling and purchase prices of the new record; returns the official price when the file has one."""
    official = rec.get("official_price")
    selling = rec.get("selling_price")
    if official is not None:
        selling = min(selling, official) if selling is not None else official
    if selling is None:
        selling = ZERO
        item.issues.append(Issue("no_price", "selling_price", "No price in the file: selling price is 0. Set it before selling.", "warning"))
    rec["selling_price"] = selling
    rec.setdefault("purchase_price", ZERO)
    rec.setdefault("min_stock", 15)
    item.data = rec
    return official


def _fill_create_stock(rec: dict, cand: Candidate, item: PlanItem) -> None:
    if not cand.lots:
        return
    item.lots = _merge_lots(cand.lots)
    if not rec["purchase_price"]:
        item.issues.append(Issue("stock_cost_zero", "purchase_price",
                                 "Opening stock is added but purchase_price is 0: the stock will be valued at 0 in reports. Add purchase_price to value it.", "warning"))


def plan_price_list(rows: list[CleanRow], existing: list[MedSnap], options: ImportOptions, today: dt.date) -> Plan:
    """A price list never creates medicines: a row either finds one medicine or is reported."""
    index = MedicineIndex(existing)
    plan = Plan("price_list")
    plan.approved = options.allow_large_price_changes
    plan.approved = options.allow_large_price_changes
    for r in rows:
        if not r.ok:
            plan.items.append(PlanItem("error", [r.line], r.label(), issues=r.issues, reason="; ".join(i.message for i in r.errors)))
    for cand in merge_rows([r for r in rows if r.ok]):
        d = cand.data
        if cand.conflict:
            plan.items.append(PlanItem("conflict", cand.lines, cand.label(), issues=cand.issues, reason=cand.conflict,
                                       conflict_fields=cand.conflict_fields))
            continue
        match = index.find(d)
        if match.status == "conflict":
            plan.items.append(PlanItem("conflict", cand.lines, cand.label(), issues=cand.issues, reason=match.reason))
            continue
        if match.status == "none":
            plan.items.append(PlanItem("unmatched", cand.lines, cand.label(), issues=cand.issues,
                                       reason="No medicine in the catalog matches this row. Import it into the catalog first."))
            continue
        m = match.medicine
        item = PlanItem("update", cand.lines, cand.label(), medicine_id=m.id, via=match.via, issues=list(cand.issues),
                        effective_date=d.get("effective_date"))
        if item.effective_date and item.effective_date > today:
            item.action = "held"
            item.reason = f"Effective date {item.effective_date} is in the future. Import the list on or after that day."
            plan.items.append(item)
            continue
        old_col = d.get("old_official_price")
        if old_col is not None and m.official_price is not None and old_col != m.official_price:
            item.issues.append(Issue("old_price_mismatch", "old_official_price",
                                     f"The file says the old price was {old_col}, the catalog has {m.official_price}.", "warning"))
        _price_for_update(m, {"official_price": d["official_price"]}, ImportOptions(
            overwrite=False, allow_large_price_changes=options.allow_large_price_changes,
            max_price_change_pct=options.max_price_change_pct), item)
        if not item.price:
            item.action, item.reason = ("held", item.held_price) if item.held_price else ("unchanged", "")
        plan.items.append(item)
    plan.items.sort(key=lambda i: i.lines[0])
    return plan
