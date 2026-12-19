"""What one pack unit is worth, stated on the pack numbers and nothing else.

Split out of `app.shared.stock`: `tablets_per_box` and the three helpers that only do pack arithmetic take no
session and touch no ORM row. `app.shared.stock` re-exports all four, so every existing import keeps working.
"""

from app.shared.values import D


def tablets_per_box(med) -> int:
    return max(1, med.strips_per_box or 1) * max(1, med.tablets_per_strip or 1)


def ledger_tablets(med, tablets: int) -> dict:
    """quantity_change and units_per_box for a stock movement already counted in tablets (a loose-tablet transfer)."""
    upb = tablets_per_box(med) if med is not None else 1
    return {"quantity_change": tablets, "units_per_box": upb}


def _size_in_tablets(unit: str, tpb: int, tps: int) -> int:
    """The unit_size rule stated on the two pack numbers, so a sale line's own pack can be used instead of the
    medicine's current one."""
    if unit == "box":
        return tpb
    if unit == "strip":
        if tpb <= tps:  # a box of one strip is not sold by strip
            raise ValueError("This medicine is not sold by strip.")
        return tps
    if unit == "tablet":
        if tpb <= 1:
            raise ValueError("This medicine is not sold by tablet.")
        return 1
    raise ValueError("Unknown unit.")


def unit_cost_share(line_cost, line_unit: str, med, unit: str, line=None):
    """What one returned unit costs against a line that was sold in `line_unit`.

    A line sold by the box carries the box cost, so strips or tablets handed back off it are a fraction of that
    box, never a whole box. A line sold by the tablet already carries the per-tablet cost. The fraction is taken
    on the pack the line was sold under when the caller passes the sale line: a pack correction made after the
    sale must not move the cost the shop takes off. A line from before migration 0066 records no pack, so it
    falls back to the medicine's pack, the only answer an old row leaves. An unknown unit keeps the line's own
    cost, which is what the code did before."""
    base = line_unit or "box"
    want = unit or base
    tpb = int(getattr(line, "tablets_per_box", 0) or 0)
    tps = int(getattr(line, "tablets_per_strip", 0) or 0)
    if (tpb <= 0 or tps <= 0) and med is not None:
        tpb, tps = tablets_per_box(med), max(1, med.tablets_per_strip or 1)
    if tpb <= 0 or tps <= 0:
        return D(line_cost)
    try:
        line_size = _size_in_tablets(base, tpb, tps)
        unit_s = _size_in_tablets(want, tpb, tps)
    except ValueError:
        return D(line_cost)
    if not line_size or line_size == unit_s:
        return D(line_cost)
    return D(line_cost) * D(unit_s) / D(line_size)


PACK_REFUSAL_AR = {
    "This medicine is not sold by strip.": "الدواء ده بيتباع بالعلبة بس، مش بالشريط",
    "This medicine is not sold by tablet.": "الدواء ده بيتباع بالعلبة بس، مش بالحبة",
}


def pack_refusal(med, exc) -> str:
    """The refusal a person reads when a movement asks for a unit this medicine's pack numbers do not support.

    One sentence, one shape, wherever the movement comes from - the till, a transfer, a return, a recall: the Arabic
    sentence naming the medicine, then the server's own English sentence in brackets. A medicine with no pack size
    configured stores 1/1, so "one tablet" would otherwise mean one box and a tablet transfer would move a box
    (#2567). Blocking the movement is recoverable; a stock value thirty times wrong is found months later."""
    ar = PACK_REFUSAL_AR.get(str(exc))
    if ar is None:
        return f"{med.name_en}: {exc}"
    return f"{med.name_ar or med.name_en}: {ar}. ({med.name_en}: {exc})"
