"""Write the synthetic Egyptian-style sample files used by the catalog import tests and the demo.

Brand and company names are real market names so the data looks like the real file; strengths, pack sizes, prices,
GTINs and EGS codes are INVENTED (GTINs carry valid check digits under the Egyptian GS1 prefix 622). Never treat
them as a price reference. The owner's real catalog replaces them.

    python scripts/make_sample_catalog.py            # rewrites scripts/sample_data/*.csv (deterministic)
"""
import csv
import hashlib
from decimal import Decimal
from pathlib import Path

OUT = Path(__file__).resolve().parent / "sample_data"

# (name_en, name_ar, active ingredient, company, form, [(strength, pack, strips, per_strip, price)], category, rx)
PRODUCTS = [
    ("Panadol", "بانادول", "Paracetamol", "GlaxoSmithKline", "Tablet", [("500 mg", "24 Tablets", 2, 12, "36.50")], "Analgesic", False),
    ("Panadol Extra", "بانادول اكسترا", "Paracetamol + Caffeine", "GlaxoSmithKline", "Tablet", [("500 mg/65 mg", "24 Tablets", 2, 12, "48.00")], "Analgesic", False),
    ("Cataflam", "كاتافلام", "Diclofenac Potassium", "Novartis", "Tablet", [("50 mg", "20 Tablets", 2, 10, "52.25")], "NSAID", False),
    ("Voltaren", "فولتارين", "Diclofenac Sodium", "Novartis", "Tablet", [("50 mg", "20 Tablets", 2, 10, "61.00"), ("75 mg", "20 Tablets", 2, 10, "74.50")], "NSAID", False),
    ("Brufen", "بروفين", "Ibuprofen", "Abbott", "Tablet", [("400 mg", "30 Tablets", 3, 10, "44.75"), ("600 mg", "30 Tablets", 3, 10, "63.00")], "NSAID", False),
    ("Augmentin", "اوجمنتين", "Amoxicillin + Clavulanic acid", "GlaxoSmithKline", "Tablet", [("625 mg", "14 Tablets", 2, 7, "118.00"), ("1 g", "14 Tablets", 2, 7, "168.50")], "Antibiotic", True),
    ("Augmentin", "اوجمنتين", "Amoxicillin + Clavulanic acid", "GlaxoSmithKline", "Suspension", [("228 mg/5 ml", "100 ml", 1, 1, "92.00")], "Antibiotic", True),
    ("Amoxil", "اموكسيل", "Amoxicillin", "GlaxoSmithKline", "Capsule", [("500 mg", "16 Capsules", 2, 8, "58.00")], "Antibiotic", True),
    ("Zithromax", "زيثروماكس", "Azithromycin", "Pfizer", "Tablet", [("500 mg", "3 Tablets", 1, 3, "112.50")], "Antibiotic", True),
    ("Flagyl", "فلاجيل", "Metronidazole", "Sanofi", "Tablet", [("500 mg", "20 Tablets", 2, 10, "27.50")], "Antibiotic", True),
    ("Ciprofar", "سيبروفار", "Ciprofloxacin", "Pharco", "Tablet", [("500 mg", "10 Tablets", 1, 10, "49.00")], "Antibiotic", True),
    ("Concor", "كونكور", "Bisoprolol", "Merck", "Tablet", [("5 mg", "30 Tablets", 3, 10, "86.00"), ("10 mg", "30 Tablets", 3, 10, "119.00")], "Cardiovascular", True),
    ("Norvasc", "نورفاسك", "Amlodipine", "Pfizer", "Tablet", [("5 mg", "30 Tablets", 3, 10, "78.50"), ("10 mg", "30 Tablets", 3, 10, "115.00")], "Cardiovascular", True),
    ("Lipitor", "ليبيتور", "Atorvastatin", "Pfizer", "Tablet", [("10 mg", "30 Tablets", 3, 10, "136.00"), ("20 mg", "30 Tablets", 3, 10, "198.00"), ("40 mg", "30 Tablets", 3, 10, "275.00")], "Cardiovascular", True),
    ("Cardura", "كارديورا", "Doxazosin", "Pfizer", "Tablet", [("4 mg", "20 Tablets", 2, 10, "92.75")], "Cardiovascular", True),
    ("Lasix", "لازيكس", "Furosemide", "Sanofi", "Tablet", [("40 mg", "20 Tablets", 2, 10, "21.50")], "Diuretic", True),
    ("Aspocid", "اسبوسيد", "Aspirin", "Pharco", "Tablet", [("75 mg", "30 Tablets", 3, 10, "18.00")], "Cardiovascular", False),
    ("Plavix", "بلافيكس", "Clopidogrel", "Sanofi", "Tablet", [("75 mg", "28 Tablets", 2, 14, "322.00")], "Cardiovascular", True),
    ("Glucophage", "جلوكوفاج", "Metformin", "Merck", "Tablet", [("500 mg", "50 Tablets", 5, 10, "46.25"), ("850 mg", "30 Tablets", 3, 10, "49.00"), ("1000 mg", "30 Tablets", 3, 10, "58.50")], "Antidiabetic", True),
    ("Amaryl", "اماريل", "Glimepiride", "Sanofi", "Tablet", [("2 mg", "30 Tablets", 3, 10, "69.00"), ("4 mg", "30 Tablets", 3, 10, "98.00")], "Antidiabetic", True),
    ("Januvia", "جانوفيا", "Sitagliptin", "MSD", "Tablet", [("100 mg", "28 Tablets", 2, 14, "548.00")], "Antidiabetic", True),
    ("Lantus", "لانتوس", "Insulin glargine", "Sanofi", "Injection", [("100 IU/ml", "10 ml vial", 1, 1, "612.00")], "Antidiabetic", True),
    ("Nexium", "نكسيوم", "Esomeprazole", "AstraZeneca", "Tablet", [("20 mg", "14 Tablets", 2, 7, "154.00"), ("40 mg", "14 Tablets", 2, 7, "209.00")], "Gastrointestinal", True),
    ("Controloc", "كونترولوك", "Pantoprazole", "Takeda", "Tablet", [("40 mg", "14 Tablets", 2, 7, "132.50")], "Gastrointestinal", True),
    ("Antinal", "انتينال", "Nifuroxazide", "Amoun", "Capsule", [("200 mg", "24 Capsules", 2, 12, "39.00")], "Gastrointestinal", False),
    ("Buscopan", "بسكوبان", "Hyoscine butylbromide", "Sanofi", "Tablet", [("10 mg", "20 Tablets", 2, 10, "34.25")], "Gastrointestinal", False),
    ("Motilium", "موتيليوم", "Domperidone", "Janssen", "Tablet", [("10 mg", "30 Tablets", 3, 10, "41.00")], "Gastrointestinal", False),
    ("Digestin", "ديجستين", "Pancreatin", "EVA Pharma", "Tablet", [("", "30 Tablets", 3, 10, "29.50")], "Gastrointestinal", False),
    ("Ventolin", "فنتولين", "Salbutamol", "GlaxoSmithKline", "Inhaler", [("100 mcg", "200 doses", 1, 1, "42.50")], "Respiratory", True),
    ("Symbicort", "سيمبيكورت", "Budesonide + Formoterol", "AstraZeneca", "Inhaler", [("160/4.5 mcg", "120 doses", 1, 1, "396.00")], "Respiratory", True),
    ("Flumox", "فلوموكس", "Amoxicillin", "EIPICO", "Capsule", [("500 mg", "16 Capsules", 2, 8, "36.00")], "Antibiotic", True),
    ("Claritine", "كلارتين", "Loratadine", "Bayer", "Tablet", [("10 mg", "10 Tablets", 1, 10, "33.50")], "Antihistamine", False),
    ("Telfast", "تلفاست", "Fexofenadine", "Sanofi", "Tablet", [("120 mg", "10 Tablets", 1, 10, "65.00"), ("180 mg", "10 Tablets", 1, 10, "78.00")], "Antihistamine", False),
    ("Zyrtec", "زيرتك", "Cetirizine", "UCB", "Tablet", [("10 mg", "20 Tablets", 2, 10, "38.00")], "Antihistamine", False),
    ("Mucosolvan", "ميوكوسولفان", "Ambroxol", "Sanofi", "Syrup", [("30 mg/5 ml", "120 ml", 1, 1, "35.75")], "Respiratory", False),
    ("Bepanthen", "بيبانثين", "Dexpanthenol", "Bayer", "Cream", [("5%", "30 g", 1, 1, "78.00")], "Dermatology", False),
    ("Fucidin", "فيوسيدين", "Fusidic acid", "LEO Pharma", "Cream", [("2%", "15 g", 1, 1, "57.50")], "Dermatology", True),
    ("Betadine", "بيتادين", "Povidone iodine", "Mundipharma", "Solution", [("10%", "120 ml", 1, 1, "31.00")], "Antiseptic", False),
    ("Dermazole", "ديرمازول", "Ketoconazole", "Pharco", "Cream", [("2%", "20 g", 1, 1, "24.50")], "Dermatology", False),
    ("Voltaren Emulgel", "فولتارين ايمولجيل", "Diclofenac diethylamine", "Novartis", "Gel", [("1%", "50 g", 1, 1, "64.00")], "NSAID", False),
    ("Otrivin", "اوتريفين", "Xylometazoline", "GlaxoSmithKline", "Spray", [("0.1%", "10 ml", 1, 1, "29.75")], "Respiratory", False),
    ("Vitamin C", "فيتامين سي", "Ascorbic acid", "Pharco", "Tablet", [("1000 mg", "20 Tablets", 2, 10, "38.50")], "Vitamins", False),
    ("Neurobion", "نيوروبيون", "Vitamin B1 + B6 + B12", "Merck", "Tablet", [("", "30 Tablets", 3, 10, "47.25")], "Vitamins", False),
    ("Calcium Sandoz", "كالسيوم ساندوز", "Calcium", "Novartis", "Tablet", [("500 mg", "20 Tablets", 2, 10, "72.00")], "Vitamins", False),
    ("Ferrous Fumarate", "حديد فومارات", "Iron", "Memphis", "Capsule", [("350 mg", "30 Capsules", 3, 10, "31.50")], "Vitamins", False),
    ("Folic Acid", "فوليك اسيد", "Folic acid", "Memphis", "Tablet", [("5 mg", "20 Tablets", 2, 10, "14.00")], "Vitamins", False),
    ("Cymbalta", "سيمبالتا", "Duloxetine", "Eli Lilly", "Capsule", [("30 mg", "14 Capsules", 2, 7, "188.00"), ("60 mg", "14 Capsules", 2, 7, "266.00")], "Neurology", True),
    ("Xanax", "زاناكس", "Alprazolam", "Pfizer", "Tablet", [("0.5 mg", "30 Tablets", 3, 10, "26.00")], "Psychiatric", True),
    ("Neurontin", "نيورونتين", "Gabapentin", "Pfizer", "Capsule", [("300 mg", "30 Capsules", 3, 10, "162.00")], "Neurology", True),
    ("Levothyrox", "ليفوثيروكس", "Levothyroxine", "Merck", "Tablet", [("50 mcg", "50 Tablets", 5, 10, "41.50"), ("100 mcg", "50 Tablets", 5, 10, "48.00")], "Endocrine", True),
    ("Cortal", "كورتال", "Prednisolone", "EIPICO", "Tablet", [("5 mg", "20 Tablets", 2, 10, "13.75")], "Endocrine", True),
    ("Duphaston", "دوفاستون", "Dydrogesterone", "Abbott", "Tablet", [("10 mg", "20 Tablets", 2, 10, "158.00")], "Gynecology", True),
    ("Cipro IV", "سيبرو وريد", "Ciprofloxacin", "Pharco", "Injection", [("200 mg/100 ml", "100 ml bag", 1, 1, "38.00")], "Antibiotic", True),
    ("Rocephin", "روسيفين", "Ceftriaxone", "Roche", "Injection", [("1 g", "1 vial", 1, 1, "69.50")], "Antibiotic", True),
    ("Oral Rehydration Salts", "املاح معالجة الجفاف", "ORS", "EIPICO", "Sachet", [("", "10 Sachets", 1, 10, "16.50")], "Gastrointestinal", False),
    ("Bisolvon", "بيزولفون", "Bromhexine", "Sanofi", "Syrup", [("4 mg/5 ml", "100 ml", 1, 1, "22.00")], "Respiratory", False),
    ("Pediatric Paracetamol", "باراسيتامول اطفال", "Paracetamol", "EVA Pharma", "Suppository", [("125 mg", "10 Suppositories", 1, 10, "19.75")], "Analgesic", False),
    ("Nurofen", "نوروفين", "Ibuprofen", "Reckitt", "Syrup", [("100 mg/5 ml", "100 ml", 1, 1, "53.00")], "Analgesic", False),
    ("Dolo-Neurobion", "دولو نيوروبيون", "Diclofenac + B vitamins", "Merck", "Capsule", [("", "20 Capsules", 2, 10, "84.00")], "NSAID", True),
    ("Arcoxia", "اركوكسيا", "Etoricoxib", "MSD", "Tablet", [("60 mg", "14 Tablets", 2, 7, "139.00"), ("90 mg", "14 Tablets", 2, 7, "168.00"), ("120 mg", "14 Tablets", 2, 7, "199.00")], "NSAID", True),
]

COLUMNS = ["barcode", "gtin", "egs_code", "name_en", "name_ar", "brand_name", "active_ingredient", "category", "manufacturer",
           "dosage_form", "strength", "package_size", "strips_per_box", "tablets_per_strip", "requires_prescription",
           "official_price", "purchase_price", "selling_price", "min_stock"]


def check_digit(body: str) -> int:
    return (10 - sum(int(c) * (3 if i % 2 == 0 else 1) for i, c in enumerate(reversed(body))) % 10) % 10


def gtin13(seed: str) -> str:
    n = int(hashlib.sha256(seed.encode()).hexdigest(), 16) % 10**9
    body = "622" + str(n).zfill(9)          # 622 = GS1 Egypt
    return body + str(check_digit(body))


def build_rows() -> list[dict]:
    rows = []
    for name, ar, ingredient, company, form, variants, category, rx in PRODUCTS:
        for strength, pack, strips, per_strip, price in variants:
            seed = f"{name}|{strength}|{form}|{pack}"
            code = gtin13(seed)
            official = Decimal(price)
            cost = (official * Decimal("0.82")).quantize(Decimal("0.01"))   # about the usual 18% margin
            rows.append({
                "barcode": code, "gtin": "0" + code,
                "egs_code": "EG-" + str(100000 + int(hashlib.sha256(("egs" + seed).encode()).hexdigest(), 16) % 899999) + "-" + code[3:9],
                "name_en": name, "name_ar": ar, "brand_name": name, "active_ingredient": ingredient, "category": category,
                "manufacturer": company, "dosage_form": form, "strength": strength, "package_size": pack,
                "strips_per_box": strips, "tablets_per_strip": per_strip, "requires_prescription": "yes" if rx else "no",
                "official_price": price, "purchase_price": cost, "selling_price": price, "min_stock": 10,
            })
    return rows


def write_csv(path: Path, header: list[str], rows: list[dict]):
    with path.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=header, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    rows = build_rows()
    write_csv(OUT / "egypt_catalog_sample.csv", COLUMNS, rows)

    # A messy file like the ones owners really get: Arabic digits, spaces, a copy of a row, bad codes, a missing name.
    messy = [dict(r) for r in rows[:12]]
    messy[0]["official_price"] = "٣٦٫٥٠"                       # Arabic digits and decimal mark
    messy[1]["name_en"] = "  Panadol   Extra "                  # stray spaces
    messy.append(dict(rows[3]))                                 # exact copy of a row
    dup = dict(rows[4]); dup["official_price"] = "99.00"        # same product, different price: conflict
    messy.append(dup)
    messy.append({**rows[5], "gtin": "06220000000009", "barcode": "6220000000009", "name_en": "Bad GTIN Item"})
    messy.append({**rows[6], "barcode": "6.22E+12", "gtin": "", "name_en": "Excel Damaged Barcode"})
    messy.append({**rows[7], "name_en": "", "name_ar": "", "barcode": "6221111111116", "gtin": ""})
    messy.append({"name_en": "Locally Made Cough Syrup", "name_ar": "شراب كحة محلي", "dosage_form": "شراب", "strength": "100 ml",
                  "manufacturer": "Local Pharma", "official_price": "21,50", "category": "Respiratory"})  # no barcode at all
    messy.append({**rows[8], "official_price": "-5"})
    write_csv(OUT / "egypt_catalog_messy_sample.csv", COLUMNS, messy)

    # Official price list: raises, a cut, a big jump (held), one unknown product, one row with a wrong "old price".
    plist = []
    for i, r in enumerate(rows[:40]):
        old = Decimal(r["official_price"])
        new = (old * Decimal("1.10")).quantize(Decimal("0.25")) if i % 3 == 0 else old
        if i == 1:
            new = (old * Decimal("0.90")).quantize(Decimal("0.25"))
        if i == 2:
            new = old * 3
        plist.append({"gtin": r["gtin"], "name_en": r["name_en"], "strength": r["strength"], "official_price": new,
                      "old_official_price": old, "effective_date": "2026-11-20"})
    plist.append({"gtin": "", "name_en": "Unknown Brand X", "strength": "10 mg", "official_price": "55.00", "old_official_price": "50.00", "effective_date": "2026-11-20"})
    plist.append({"gtin": rows[10]["gtin"], "name_en": rows[10]["name_en"], "strength": rows[10]["strength"], "official_price": "70.00",
                  "old_official_price": "1.00", "effective_date": "2026-11-20"})
    write_csv(OUT / "egypt_price_list_sample.csv", ["gtin", "name_en", "strength", "official_price", "old_official_price", "effective_date"], plist)
    print(f"{len(rows)} catalog rows, {len(messy)} messy rows, {len(plist)} price-list rows -> {OUT}")


if __name__ == "__main__":
    main()
