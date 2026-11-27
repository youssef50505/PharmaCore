"""Catalog import pipeline, pure layers: normalize, readers, validation, dedupe, matching, price rules, planner.
No database and no HTTP here."""
import datetime as dt
import io
import sys
from decimal import Decimal as D
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.modules.catalog.importing import normalize as N  # noqa: E402
from app.modules.catalog.importing.dedupe import merge_rows  # noqa: E402
from app.modules.catalog.importing.matching import MedicineIndex, MedSnap  # noqa: E402
from app.modules.catalog.importing.planner import plan_catalog, plan_price_list  # noqa: E402
from app.modules.catalog.importing.prices import plan_price_change, selling_after  # noqa: E402
from app.modules.catalog.importing.readers import FileProblem, RawRow, read_table  # noqa: E402
from app.modules.catalog.importing.schema import ImportOptions  # noqa: E402
from app.modules.catalog.importing.validation import validate_row, validate_table  # noqa: E402

SAMPLES = Path(__file__).resolve().parent.parent / "scripts" / "sample_data"
OPT = ImportOptions()


def gtin(n: int) -> str:
    body = "622" + str(n).zfill(9)
    return body + str(N.gs1_check_digit(body))


def raw(line=2, **v):
    return RawRow(line=line, values=v)


def clean(line=2, kind="catalog", **v):
    return validate_row(raw(line, **v), kind)


# ---------------------------------------------------------------- normalize

@pytest.mark.parametrize("text,want", [
    ("12.5", "12.5"), ("12,50", "12.50"), ("1,250", "1250"), ("1,250.75", "1250.75"), ("1.250,75", "1250.75"),
    ("١٢٫٥", "12.5"), ("EGP 36.5", "36.5"), ("36.50 جنيه", "36.50"), ("  7 ", "7"), (12.5, "12.5"), (7, "7"),
])
def test_parse_decimal_accepts_real_world_spellings(text, want):
    assert N.parse_decimal(text) == D(want)


@pytest.mark.parametrize("bad", ["abc", "12.5.5", "1e5", "nan", float("nan"), float("inf"), True])
def test_parse_decimal_rejects_non_numbers(bad):
    with pytest.raises(ValueError):
        N.parse_decimal(bad)


def test_blank_numbers_are_none_not_zero():
    assert N.parse_decimal("") is None and N.parse_decimal(None) is None and N.parse_decimal("   ") is None


def test_parse_int_rejects_fractions():
    assert N.parse_int("24") == 24 and N.parse_int(24.0) == 24
    with pytest.raises(ValueError):
        N.parse_int("2.5")


def test_gtin_check_digit_and_validity():
    assert N.gs1_check_digit("400638133393") == 1          # published GS1 example: 4006381333931
    assert N.is_valid_gtin("4006381333931")
    assert not N.is_valid_gtin("4006381333932")
    assert not N.is_valid_gtin("12345") and not N.is_valid_gtin("40063813339a1")
    assert N.to_gtin14("4006381333931") == "04006381333931"
    assert N.gtin_to_barcode("04006381333931") == "4006381333931"
    assert N.gtin_to_barcode("14006381333938") == "14006381333938"


def test_excel_float_codes_keep_their_digits_and_scientific_is_left_for_rejection():
    assert N.code_text(6223000123456.0) == "6223000123456"
    assert N.code_text(6223000123456) == "6223000123456"
    assert N.code_text("٦٢٢٣٠٠٠١٢٣٤٥٦") == "6223000123456"
    assert "E+" in N.code_text("6.22E+12")
    assert not N.is_plausible_barcode("6.22E+12")


def test_internal_barcode_is_a_valid_ean13_in_the_store_range_and_stable():
    a = N.internal_barcode("panadol|500mg")
    assert a == N.internal_barcode("panadol|500mg")
    assert a != N.internal_barcode("panadol|500mg", 1)
    assert len(a) == 13 and a[0] == "2" and N.is_valid_gtin(a)


def test_egs_code_shape():
    assert N.is_valid_egs("EG-100001-ABC123") and N.is_valid_egs(N.normalize_egs(" eg-100001-abc123 "))
    assert not N.is_valid_egs("100001") and not N.is_valid_egs("EG-1-X")


def test_product_key_ignores_case_spaces_punctuation_and_arabic_spelling_variants():
    a = N.product_key("Panadol ", "", "500 MG", "Tablet", "24 Tablets", "GSK")
    b = N.product_key("PANADOL", "", "500mg", "tablet", "24-tablets", "g.s.k")
    assert a == b
    assert N.name_key("أدوية") == N.name_key("ادويه")
    assert N.product_key("Panadol", "", "", "Tablet", "", "") != N.product_key("Panadol", "", "500mg", "Tablet", "", "")


def test_bool_parsing_english_and_arabic():
    assert N.parse_bool("Yes") is True and N.parse_bool("نعم") is True and N.parse_bool("Rx") is True
    assert N.parse_bool("لا") is False and N.parse_bool("0") is False and N.parse_bool("") is None
    with pytest.raises(ValueError):
        N.parse_bool("maybe")


# ---------------------------------------------------------------- readers

def test_csv_utf8_bom_and_semicolons():
    data = "\ufeffbarcode;name_en;official_price\n6221;Panadol;36,50\n".encode("utf-8")
    t = read_table(data, "x.csv")
    assert t.columns == ["barcode", "name_en", "official_price"]
    assert t.rows[0].line == 2 and t.rows[0].values["official_price"] == "36,50"


def test_csv_windows_arabic_cp1256_is_decoded():
    data = "الباركود,الاسم العربي,سعر الجمهور\n6221,بانادول,36.5\n".encode("cp1256")
    t = read_table(data, "x.csv")
    assert t.columns == ["barcode", "name_ar", "official_price"]
    assert t.rows[0].values["name_ar"] == "بانادول"


def test_header_found_below_a_title_and_unknown_columns_are_reported():
    data = b"EDA price list November\n\nBarcode,Name,Colour,Public Price\n6221,Panadol,red,36.5\n"
    t = read_table(data, "x.csv")
    assert t.columns == ["barcode", "name_en", "official_price"]
    assert t.ignored_headers == ["Colour"]
    assert t.rows[0].line == 4


def test_blank_rows_are_skipped_but_line_numbers_stay_true():
    t = read_table(b"barcode,name_en\n6221,A\n,\n\n6222,B\n", "x.csv")
    assert [r.line for r in t.rows] == [2, 5]


def test_xlsx_numeric_cells_dates_and_title_rows():
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.append(["Price list"])
    ws.append(["gtin", "name_en", "official_price", "effective_date"])
    ws.append([int(gtin(9)), "Panadol", 36.5, dt.datetime(2026, 11, 20)])
    buf = io.BytesIO()
    wb.save(buf)
    t = read_table(buf.getvalue(), "list.xlsx")
    assert t.kind == "xlsx" and t.rows[0].line == 3
    c = validate_row(t.rows[0], "price_list")
    assert c.ok, c.issues
    assert c.data["gtin"] == gtin(9).zfill(14)


@pytest.mark.parametrize("data,name,code", [
    (b"", "x.csv", "empty_file"),
    (b"a,b\n1,2\n", "x.csv", "no_header"),
    (b"barcode,name_en\n", "x.csv", "no_rows"),
    (b"\xff\xfe\x00bad", "x.csv", "no_header"),
    (b"barcode,name_en\n1,a\n", "x.xls", "old_excel"),
    (b"barcode,name_en\n1,a\n", "x.pdf", "unsupported_type"),
    (b"PK\x03\x04not really a zip", "x.xlsx", "bad_xlsx"),
])
def test_unreadable_files_get_a_clear_code(data, name, code):
    with pytest.raises(FileProblem) as e:
        read_table(data, name)
    assert e.value.code == code


def test_row_cap():
    body = "barcode,name_en\n" + "".join(f"{i},n\n" for i in range(30))
    with pytest.raises(FileProblem) as e:
        read_table(body.encode(), "x.csv", max_rows=5)
    assert e.value.code == "too_many_rows"


# ---------------------------------------------------------------- validation

def test_valid_row_normalizes_everything():
    c = clean(barcode=6223000123456.0, gtin="", name_en=" Panadol  ", name_ar="بانادول", dosage_form="TABS", official_price="36,5",
              requires_prescription="لا", strips_per_box="2", tablets_per_strip="12")
    assert c.ok, c.issues
    d = c.data
    assert d["barcode"] == "6223000123456" and d["name_en"] == "Panadol" and d["dosage_form"] == "Tablet"
    assert d["official_price"] == D("36.50") and d["requires_prescription"] is False and d["strips_per_box"] == 2


def test_barcode_that_is_a_valid_gtin_also_becomes_the_gtin():
    code = gtin(5)
    c = clean(barcode=code, name_en="A")
    assert c.data["gtin"] == code.zfill(14)


def test_invalid_gtin_is_an_error_not_a_guess():
    c = clean(gtin="6220000000009", name_en="A")
    assert not c.ok and c.errors[0].code == "bad_gtin"


def test_scientific_notation_barcode_is_rejected():
    c = clean(barcode="6.22E+12", name_en="A")
    assert [e.code for e in c.errors] == ["bad_barcode"]


@pytest.mark.parametrize("field,value,code", [
    ("official_price", "-5", "bad_price"), ("official_price", "0", "bad_price"), ("official_price", "abc", "bad_number"),
    ("official_price", "1e30", "bad_number"), ("official_price", "999999999999", "price_too_large"),
    ("purchase_price", "-1", "bad_price"), ("min_stock", "-3", "out_of_range"), ("strips_per_box", "0", "out_of_range"),
    ("tablets_per_strip", "2.5", "bad_number"), ("requires_prescription", "maybe", "bad_flag"), ("egs_code", "123", "bad_egs"),
])
def test_bad_values_become_coded_errors(field, value, code):
    c = clean(barcode="ABC123", name_en="A", **{field: value})
    assert code in [e.code for e in c.errors], c.issues


def test_zero_selling_and_purchase_price_are_allowed():
    c = clean(barcode="ABC123", name_en="A", selling_price="0", purchase_price="0")
    assert c.ok


def test_price_with_extra_decimals_is_rounded_with_a_warning():
    c = clean(barcode="ABC123", name_en="A", official_price="36.505")
    assert c.ok and c.data["official_price"] == D("36.51") and c.warnings[0].code == "price_rounded"


def test_name_rules():
    assert clean(barcode="ABC123").errors[0].code == "missing_name"
    only_ar = clean(barcode="ABC123", name_ar="بانادول")
    assert only_ar.ok and "name_en" not in only_ar.data
    # one "name" column holding Arabic goes to name_ar
    c = clean(barcode="ABC123", name_en="بانادول")
    assert c.data["name_ar"] == "بانادول"
    c = clean(barcode="ABC123", name_ar="Panadol")
    assert c.data["name_en"] == "Panadol"


def test_too_long_text_is_an_error_not_a_silent_cut():
    c = clean(barcode="ABC123", name_en="x" * 161)
    assert c.errors[0].code == "too_long"


def test_no_identifier_is_a_warning_in_a_catalog():
    c = clean(name_en="Local Syrup")
    assert c.ok and [w.code for w in c.warnings] == ["no_identifier"]


def test_price_list_needs_a_price_and_a_way_to_find_the_medicine():
    assert clean(kind="price_list", barcode="ABC123").errors[0].code == "missing_price"
    assert clean(kind="price_list", official_price="5").errors[0].code == "no_identifier"
    assert clean(kind="price_list", name_en="A", official_price="5").ok


def test_effective_date_formats():
    for text in ("2026-11-20", "20/11/2026", "٢٠/١١/٢٠٢٦", dt.date(2026, 11, 20), dt.datetime(2026, 11, 20, 9, 0)):
        assert clean(kind="price_list", barcode="ABC123", official_price="5", effective_date=text).data["effective_date"] == dt.date(2026, 11, 20)
    assert clean(kind="price_list", barcode="ABC123", official_price="5", effective_date="31/02/2026").errors[0].code == "bad_date"


def test_selling_above_official_warns():
    c = clean(barcode="ABC123", name_en="A", official_price="10", selling_price="12")
    assert c.ok and any(w.code == "selling_above_official" for w in c.warnings)


# ---------------------------------------------------------------- dedupe

def test_identical_rows_merge_with_a_warning():
    rows = [clean(2, barcode="ABC123", name_en="A", official_price="5"), clean(9, barcode="ABC123", name_en="a ", official_price="5")]
    out = merge_rows(rows)
    assert len(out) == 1 and out[0].lines == [2, 9] and not out[0].conflict
    assert any(i.code == "duplicate_in_file" for i in out[0].issues)


def test_rows_fill_each_others_blanks():
    out = merge_rows([clean(2, barcode="ABC123", name_en="A"), clean(3, barcode="ABC123", name_en="A", manufacturer="GSK")])
    assert out[0].data["manufacturer"] == "GSK" and not out[0].conflict


def test_disagreeing_rows_are_a_conflict_and_nothing_is_picked():
    out = merge_rows([clean(2, barcode="ABC123", name_en="A", official_price="5"), clean(3, barcode="ABC123", name_en="A", official_price="6")])
    assert len(out) == 1 and "official_price" in out[0].conflict and out[0].lines == [2, 3]


def test_rows_linked_through_a_shared_code_chain_into_one_product():
    g = gtin(7)
    out = merge_rows([clean(2, barcode="ABC123", name_en="A"), clean(3, gtin=g, egs_code="EG-100001-X1", name_en="A"),
                      clean(4, barcode="ZZZ999", egs_code="EG-100001-X1", name_en="A")])
    assert [o.lines for o in out] == [[2], [3, 4]]
    assert out[1].data["gtin"] == g.zfill(14) and out[1].data["barcode"] == "ZZZ999" and not out[1].conflict


def test_rows_without_codes_group_by_product_key():
    out = merge_rows([clean(2, name_en="Syrup", strength="100 ml"), clean(3, name_en="SYRUP", strength="100ml"), clean(4, name_en="Syrup", strength="200ml")])
    assert [o.lines for o in out] == [[2, 3], [4]]


def test_different_products_with_the_same_name_but_different_codes_stay_apart():
    out = merge_rows([clean(2, barcode="AAA111", name_en="Panadol", strength="500mg"), clean(3, barcode="BBB222", name_en="Panadol", strength="500mg")])
    assert len(out) == 2


# ---------------------------------------------------------------- matching

def snap(i, **kw):
    base = dict(name_en=f"Med {i}", name_ar=f"دواء {i}", barcode=f"BC{i:05d}")
    base.update(kw)
    return MedSnap(id=i, **base)


def test_match_by_gtin_barcode_egs_and_derived_gtin():
    g = gtin(11)
    idx = MedicineIndex([snap(1, barcode=g[:], gtin=""), snap(2, egs_code="EG-100001-ZZ"), snap(3)])
    assert idx.find({"gtin": g.zfill(14)}).medicine.id == 1          # barcode that is a valid GTIN answers to the GTIN
    assert idx.find({"egs_code": "EG-100001-ZZ"}).medicine.id == 2
    assert idx.find({"barcode": "BC00003"}).medicine.id == 3
    assert idx.find({"barcode": "NOPE99"}).status == "none"


def test_codes_pointing_at_two_medicines_are_a_conflict():
    idx = MedicineIndex([snap(1), snap(2, egs_code="EG-100001-ZZ")])
    m = idx.find({"barcode": "BC00001", "egs_code": "EG-100001-ZZ"})
    assert m.status == "conflict" and "#1" in m.reason and "#2" in m.reason


def test_name_match_only_when_codes_do_not_contradict():
    idx = MedicineIndex([snap(1, name_en="Panadol", barcode="INT1", strength="500mg", dosage_form="Tablet")])
    assert idx.find({"name_en": "PANADOL", "strength": "500 mg", "dosage_form": "tablet"}).via == "name"
    assert idx.find({"name_en": "Panadol", "strength": "500mg", "dosage_form": "Tablet", "gtin": gtin(3)}).status == "match"
    other = idx.find({"name_en": "Panadol", "strength": "500mg", "dosage_form": "Tablet", "barcode": "OTHER1"})
    assert other.status == "conflict" and "possible duplicate" in other.reason


def test_two_stored_products_with_one_key_make_a_name_match_ambiguous():
    idx = MedicineIndex([snap(1, name_en="Panadol", barcode="A1X"), snap(2, name_en="Panadol", barcode="B2X")])
    assert idx.find({"name_en": "Panadol"}).status == "conflict"


def test_gtin_mismatch_with_a_code_match_is_a_conflict():
    idx = MedicineIndex([snap(1, gtin=gtin(4).zfill(14))])
    m = idx.find({"barcode": "BC00001", "gtin": gtin(5).zfill(14)})
    assert m.status == "conflict"


# ---------------------------------------------------------------- price rules

@pytest.mark.parametrize("old_off,old_sell,new_off,want,rule", [
    (D("10"), D("10"), D("12"), D("12"), "follows"),          # was following the official price
    (D("10"), D("10"), D("8"), D("8"), "follows"),
    (D("10"), D("9"), D("12"), D("9"), "kept"),               # a discount stays
    (D("10"), D("9"), D("8"), D("8"), "capped"),              # never above the official price
    (D("10"), D("11"), D("12"), D("11"), "kept"),             # customised, still legal
    (None, D("15"), D("12"), D("12"), "capped"),              # first official price: only a cap is safe
    (None, D("9"), D("12"), D("9"), "kept"),
    (D("10"), D("0"), D("12"), D("12"), "set"),               # no selling price yet
])
def test_selling_price_follow_cap_keep_rules(old_off, old_sell, new_off, want, rule):
    assert selling_after(old_off, old_sell, new_off) == (want, rule)


def test_percent_change():
    ch = plan_price_change(D("40"), D("40"), D("46"))
    assert ch.pct == D("15.0") and ch.official_changed and ch.selling_changed
    assert plan_price_change(None, D("5"), D("6")).pct is None


# ---------------------------------------------------------------- planner (catalog)

def rows(*specs):
    return [clean(i + 2, **s) for i, s in enumerate(specs)]


def test_new_row_is_created_with_barcode_from_gtin_and_selling_price_from_official():
    g = gtin(21)
    plan = plan_catalog(rows({"gtin": g, "name_en": "A", "official_price": "10"}), [], OPT)
    it = plan.items[0]
    assert it.action == "create" and it.data["barcode"] == g and it.data["gtin"] == g.zfill(14)
    assert it.data["selling_price"] == D("10") and it.price.new_official == D("10")


def test_selling_price_in_file_above_official_is_capped_on_create():
    it = plan_catalog(rows({"barcode": "ABC123", "name_en": "A", "official_price": "10", "selling_price": "14"}), [], OPT).items[0]
    assert it.data["selling_price"] == D("10")


def test_row_without_any_code_is_refused_unless_the_owner_asks_for_internal_barcodes():
    spec = {"name_en": "Local Syrup", "strength": "100ml", "official_price": "10"}
    assert plan_catalog(rows(spec), [], OPT).items[0].action == "error"
    it = plan_catalog(rows(spec), [], ImportOptions(generate_missing_barcodes=True)).items[0]
    assert it.action == "create" and N.is_valid_gtin(it.data["barcode"])
    # same file again gives the same code
    again = plan_catalog(rows(spec), [], ImportOptions(generate_missing_barcodes=True)).items[0]
    assert again.data["barcode"] == it.data["barcode"]


def test_generated_barcodes_skip_codes_already_taken():
    spec = {"name_en": "Local Syrup", "official_price": "10"}
    first = plan_catalog(rows(spec), [], ImportOptions(generate_missing_barcodes=True)).items[0].data["barcode"]
    plan = plan_catalog(rows(spec), [snap(1, barcode=first, name_en="Other")], ImportOptions(generate_missing_barcodes=True))
    assert plan.items[0].data["barcode"] != first


def test_update_fills_blanks_but_keeps_what_the_pharmacist_typed():
    m = snap(1, manufacturer="", active_ingredient="My own text", category="General", storage_requirements="Room temp (<25°C)")
    plan = plan_catalog(rows({"barcode": "BC00001", "name_en": "Med 1", "manufacturer": "GSK", "active_ingredient": "Paracetamol",
                              "category": "Analgesic", "storage_requirements": "Below 30C"}), [m], OPT)
    ch = plan.items[0].changes
    assert set(ch) == {"manufacturer", "category", "storage_requirements"}
    assert "active_ingredient" not in ch


def test_overwrite_replaces_values_and_local_prices_only_in_overwrite_mode():
    m = snap(1, active_ingredient="old", purchase_price=D("5"), selling_price=D("8"), min_stock=15)
    spec = {"barcode": "BC00001", "name_en": "Med 1", "active_ingredient": "new", "purchase_price": "6", "min_stock": "20"}
    assert set(plan_catalog(rows(spec), [m], OPT).items[0].changes) == set()
    assert plan_catalog(rows(spec), [m], OPT).items[0].action == "unchanged"
    ch = plan_catalog(rows(spec), [m], ImportOptions(overwrite=True)).items[0].changes
    assert set(ch) == {"active_ingredient", "purchase_price", "min_stock"}


def test_name_ar_that_was_only_a_copy_of_the_english_name_is_replaced():
    m = snap(1, name_en="Panadol", name_ar="Panadol")
    ch = plan_catalog(rows({"barcode": "BC00001", "name_en": "Panadol", "name_ar": "بانادول"}), [m], OPT).items[0].changes
    assert ch["name_ar"] == ("Panadol", "بانادول")


def test_prescription_flag_turns_on_without_overwrite_but_never_silently_off():
    m = snap(1, requires_prescription=False)
    assert plan_catalog(rows({"barcode": "BC00001", "name_en": "x", "requires_prescription": "yes"}), [m], OPT).items[0].changes["requires_prescription"] == (False, True)
    m2 = snap(2, barcode="BC00002", requires_prescription=True)
    assert plan_catalog(rows({"barcode": "BC00002", "name_en": "x", "requires_prescription": "no"}), [m2], OPT).items[0].action == "unchanged"


def test_catalog_price_change_follows_rules_and_big_jumps_are_held():
    m = snap(1, official_price=D("10"), selling_price=D("10"))
    it = plan_catalog(rows({"barcode": "BC00001", "name_en": "Med 1", "official_price": "11"}), [m], OPT).items[0]
    assert it.action == "update" and it.price.new_selling == D("11") and it.price.selling_rule == "follows"
    held = plan_catalog(rows({"barcode": "BC00001", "name_en": "Med 1", "official_price": "30"}), [m], OPT).items[0]
    assert held.action == "held" and held.price is None
    ok = plan_catalog(rows({"barcode": "BC00001", "name_en": "Med 1", "official_price": "30"}), [m], ImportOptions(allow_large_price_changes=True)).items[0]
    assert ok.action == "update" and ok.price.new_official == D("30")


def test_a_held_price_does_not_block_the_other_changes_of_the_row():
    m = snap(1, official_price=D("10"), selling_price=D("10"), manufacturer="")
    it = plan_catalog(rows({"barcode": "BC00001", "name_en": "Med 1", "official_price": "30", "manufacturer": "GSK"}), [m], OPT).items[0]
    assert it.action == "update" and "manufacturer" in it.changes and it.price is None and it.held_price


def test_same_file_twice_in_one_run_creates_once_and_the_second_row_is_a_duplicate_warning():
    plan = plan_catalog(rows({"barcode": "ABC123", "name_en": "A"}, {"barcode": "ABC123", "name_en": "A"}), [], OPT)
    assert [i.action for i in plan.items] == ["create"] and plan.items[0].lines == [2, 3]


def test_errors_conflicts_are_reported_and_good_rows_still_planned():
    plan = plan_catalog(rows({"barcode": "ABC123", "name_en": "A"}, {"barcode": "BAD", "gtin": "123", "name_en": "B"},
                             {"barcode": "ZZZ999", "name_en": "C", "official_price": "1"}, {"barcode": "ZZZ999", "name_en": "C", "official_price": "2"}), [], OPT)
    assert plan.counts() == {"create": 1, "error": 1, "conflict": 1}


def test_second_row_with_the_same_product_key_but_another_barcode_is_flagged_not_created():
    plan = plan_catalog(rows({"barcode": "AAA111", "name_en": "Panadol", "strength": "500"}, {"barcode": "BBB222", "name_en": "Panadol", "strength": "500"}), [], OPT)
    assert plan.counts() == {"create": 1, "conflict": 1}
    assert "earlier row of this file" in plan.items[1].reason


def test_missing_second_name_is_filled_on_create_only():
    plan = plan_catalog(rows({"barcode": "ABC123", "name_ar": "بانادول"}), [], OPT)
    assert plan.items[0].data["name_en"] == "بانادول" and plan.items[0].issues[0].code == "name_copied"
    m = snap(1, name_en="Panadol", name_ar="بانادول")
    assert plan_catalog(rows({"barcode": "BC00001", "name_ar": "بانادول"}), [m], ImportOptions(overwrite=True)).items[0].action == "unchanged"


# ---------------------------------------------------------------- planner (price list)

TODAY = dt.date(2026, 11, 27)


def pl(specs, meds, opt=OPT):
    return plan_price_list([clean(i + 2, kind="price_list", **s) for i, s in enumerate(specs)], meds, opt, TODAY)


def test_price_list_never_creates_unknown_products_are_reported():
    plan = pl([{"barcode": "NOPE99", "official_price": "5"}], [snap(1)])
    assert plan.items[0].action == "unmatched"


def test_price_list_updates_official_and_selling_and_ignores_unchanged_rows():
    m1 = snap(1, official_price=D("10"), selling_price=D("10"))
    m2 = snap(2, barcode="BC00002", official_price=D("20"), selling_price=D("20"))
    plan = pl([{"barcode": "BC00001", "official_price": "11"}, {"barcode": "BC00002", "official_price": "20"}], [m1, m2])
    assert [i.action for i in plan.items] == ["update", "unchanged"]
    assert plan.items[0].price.new_selling == D("11")


def test_price_list_future_effective_date_is_held_past_date_applies():
    m = snap(1, official_price=D("10"), selling_price=D("10"))
    assert pl([{"barcode": "BC00001", "official_price": "11", "effective_date": "2026-12-01"}], [m]).items[0].action == "held"
    assert pl([{"barcode": "BC00001", "official_price": "11", "effective_date": "2026-11-27"}], [m]).items[0].action == "update"


def test_price_list_warns_when_the_old_price_in_the_file_is_not_ours():
    m = snap(1, official_price=D("10"), selling_price=D("10"))
    it = pl([{"barcode": "BC00001", "official_price": "11", "old_official_price": "9"}], [m]).items[0]
    assert it.action == "update" and any(i.code == "old_price_mismatch" for i in it.issues)


def test_price_list_big_change_is_held_until_allowed():
    m = snap(1, official_price=D("10"), selling_price=D("10"))
    assert pl([{"barcode": "BC00001", "official_price": "25"}], [m]).items[0].action == "held"
    assert pl([{"barcode": "BC00001", "official_price": "25"}], [m], ImportOptions(allow_large_price_changes=True)).items[0].action == "update"


def test_price_list_matches_by_product_name_when_the_file_has_no_codes():
    m = snap(1, name_en="Panadol", strength="500mg", official_price=D("10"), selling_price=D("10"))
    it = pl([{"name_en": "panadol", "strength": "500 MG", "official_price": "11"}], [m]).items[0]
    assert it.action == "update" and it.via == "name"


# ---------------------------------------------------------------- the sample files

def _sample(name):
    return read_table((SAMPLES / name).read_bytes(), name)


def test_clean_sample_catalog_validates_without_a_single_issue():
    t = _sample("egypt_catalog_sample.csv")
    cleaned = validate_table(t.rows, "catalog", OPT)
    assert len(cleaned) >= 70
    assert all(c.ok and not c.warnings for c in cleaned), [(c.line, c.issues) for c in cleaned if c.issues]
    plan = plan_catalog(cleaned, [], OPT)
    assert plan.counts() == {"create": len(cleaned)}


def test_messy_sample_reports_each_problem_once_with_its_row():
    t = _sample("egypt_catalog_messy_sample.csv")
    plan = plan_catalog(validate_table(t.rows, "catalog", OPT), [], ImportOptions(generate_missing_barcodes=True))
    by = {}
    for it in plan.items:
        by.setdefault(it.action, []).append(it)
    assert len(by["conflict"]) == 1 and "official_price" in by["conflict"][0].reason
    codes = sorted(i.code for it in by["error"] for i in it.issues if i.level == "error")
    assert codes == ["bad_barcode", "bad_gtin", "bad_price", "missing_name"]
    assert any(i.code == "duplicate_in_file" for it in by["create"] for i in it.issues)
    assert any(i.code == "barcode_generated" for it in by["create"] for i in it.issues)
    first = next(it for it in plan.items if it.lines == [2])
    assert first.data["official_price"] == D("36.50")       # Arabic digits read correctly
