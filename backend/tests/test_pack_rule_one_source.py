"""The pack size of a box is one rule, stated once (#2071).

`strips_per_box x tablets_per_strip` was written by hand in the inventory lane's reports. A second copy of a rule is
a second answer waiting to happen: the copy that says 0 for an unknown pack turns a shelf into no stock, and the copy
that divides by it raises. Every query that selects the columns instead of loading the medicine now calls
`tablets_per_box_of`, and `tablets_per_box(med)` is the same function.
"""
from types import SimpleNamespace

from app.shared.pack_cost import tablets_per_box, tablets_per_box_of


PACKS = [(None, None), (None, 10), (0, 0), (0, 10), (1, 1), (1, 10), (2, 5), (2, 10), (3, 10), (5, 7), (-1, 5)]


def test_the_pack_of_a_box_is_never_zero_and_never_negative():
    expected = {(None, None): 1, (None, 10): 10, (0, 0): 1, (0, 10): 10, (1, 1): 1, (1, 10): 10,
                (2, 5): 10, (2, 10): 20, (3, 10): 30, (5, 7): 35, (-1, 5): 5}
    for pack in PACKS:
        assert tablets_per_box_of(*pack) == expected[pack], pack


def test_the_medicine_and_the_columns_are_the_same_function():
    for spb, tps in PACKS:
        med = SimpleNamespace(strips_per_box=spb, tablets_per_strip=tps)
        assert tablets_per_box(med) == tablets_per_box_of(spb, tps), (spb, tps)


def test_the_branch_pack_expression_counts_a_legacy_zero_pack_as_one_strip():
    """A pack of 0 in a stock total reads as an empty shelf, which nobody checks (#2071).

    The schema refuses strips_per_box = 0, so this only happens on a row imported or written before it did. The
    branch's own SQL used coalesce(), which answers 0 for that row and subtracts for a negative one; the rule says 1.
    """
    from sqlalchemy import create_engine, text

    from app.shared.services import tablets_per_box_expr

    expr = str(tablets_per_box_expr().compile(compile_kwargs={"literal_binds": True}))
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE medicines (strips_per_box INTEGER, tablets_per_strip INTEGER)"))
        for spb, tps, want in [(0, 10, 10), (-1, 5, 5), (None, 10, 10), (2, 10, 20)]:
            conn.execute(text("DELETE FROM medicines"))  # one row per case, so the read cannot answer for the last
            conn.execute(text("INSERT INTO medicines VALUES (:a, :b)"), {"a": spb, "b": tps})
            got = conn.execute(text(f"SELECT {expr} FROM medicines")).scalar()
            assert got == want, (spb, tps, got, want)
