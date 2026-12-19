"""Canonical catalog fields and the header names a file may use for them."""
from dataclasses import dataclass

from app.modules.catalog.price_change_guard import DEFAULT_LIMIT_PCT

# Fields that identify a product. A row needs a name; identifiers decide which medicine it is.
IDENTIFIER_FIELDS = ("gtin", "barcode", "egs_code")

# Master data: describes the product itself. Filled on create; on update only blanks are filled
# unless the owner chooses "overwrite".
MASTER_FIELDS = (
    "name_en", "name_ar", "brand_name", "active_ingredient", "category", "manufacturer", "dosage_form",
    "strength", "package_size", "strips_per_box", "tablets_per_strip", "requires_prescription",
    "storage_requirements", "gtin", "egs_code",
)

# Pharmacy-local fields: what this pharmacy pays, charges and keeps. Set on create. On update they change
# only when the owner chooses "overwrite" and the file has the column.
LOCAL_FIELDS = ("purchase_price", "selling_price", "min_stock")

# Max stored length (matches the String(n) columns of the Medicine model).
MAX_LENGTH = {
    "name_en": 160, "name_ar": 160, "brand_name": 120, "active_ingredient": 180, "barcode": 80,
    "category": 80, "manufacturer": 120, "dosage_form": 60, "strength": 60, "package_size": 80,
    "storage_requirements": 160, "egs_code": 60, "gtin": 14, "batch_number": 80,
}

# canonical field -> header spellings (compared after normalize_header).
HEADER_ALIASES: dict[str, tuple[str, ...]] = {
    "barcode": ("barcode", "bar code", "ean", "ean13", "ean 13", "upc", "الباركود", "باركود", "كود الصنف"),
    "gtin": ("gtin", "gtin14", "gtin 14", "gs1", "gs1 gtin", "جتين"),
    "egs_code": ("egs", "egs code", "egs_code", "egs tax code", "egs_tax_code", "eta code", "eta egs", "eta", "كود egs",
                 "كود الضريبة", "كود مصلحة الضرائب"),
    "name_en": ("name en", "name_en", "name", "english name", "product name", "item name", "trade name",
                "الاسم الانجليزي", "الاسم بالانجليزي", "اسم الصنف انجليزي", "اسم الصنف",
                "اسم المستحضر بالانجليزي"),  # EDA registry
    "name_ar": ("name ar", "name_ar", "arabic name", "الاسم", "الاسم العربي", "الاسم بالعربي", "اسم الصنف عربي",
                "اسم المستحضر", "اسم المستحضر بالعربي", "المستحضر"),  # EDA registry
    "brand_name": ("brand", "brand name", "brand_name", "الماركة", "العلامة التجارية"),
    "active_ingredient": ("active ingredient", "active_ingredient", "ingredient", "generic", "generic name", "composition",
                          "scientific name", "scientific", "المادة الفعالة", "الماده الفعاله", "التركيبة", "المادة العلمية", "الاسم العلمي"),  # EDA registry
    "category": ("category", "class", "therapeutic class", "group", "التصنيف", "الفئة", "المجموعة"),
    "manufacturer": ("manufacturer", "company", "producer", "mfr", "marketing company", "الشركة", "الشركة المصنعة",
                     "الشركه المصنعه", "المصنع"),
    "dosage_form": ("dosage form", "dosage_form", "form", "pharmaceutical form", "الشكل الدوائي", "الشكل", "الشكل الصيدلي"),
    "strength": ("strength", "concentration", "dose", "التركيز", "الجرعة", "الجرعه"),
    "package_size": ("package size", "package_size", "pack", "pack size", "packing", "unit", "unit size", "pack unit", "العبوة", "العبوه", "حجم العبوة"),
    "strips_per_box": ("strips per box", "strips_per_box", "strips", "عدد الشرائط", "شرائط في العلبة"),
    "tablets_per_strip": ("tablets per strip", "tablets_per_strip", "units per strip", "عدد الاقراص في الشريط",
                          "اقراص في الشريط"),
    "requires_prescription": ("requires prescription", "requires_prescription", "prescription", "rx", "rx only",
                              "يحتاج روشتة", "روشتة", "بروشتة"),
    "storage_requirements": ("storage", "storage requirements", "storage_requirements", "التخزين", "شروط التخزين"),
    "official_price": ("official price", "official_price", "public price", "public_price", "retail price", "price",
                       "new price", "new public price", "سعر الجمهور", "السعر الرسمي", "السعر", "السعر الجديد",
                       "سعر البيع للجمهور", "سعر الجمهور الجديد", "السعر للجمهور"),  # EDA registry
    "old_official_price": ("old price", "old_price", "old public price", "previous price", "old official price",
                           "السعر القديم", "سعر الجمهور القديم"),
    "purchase_price": ("purchase price", "purchase_price", "cost", "cost price", "wholesale", "wholesale price",
                       "سعر الشراء", "سعر التكلفة", "سعر الجملة"),
    "selling_price": ("selling price", "selling_price", "sale price", "سعر البيع"),
    "min_stock": ("min stock", "min_stock", "minimum stock", "reorder level", "الحد الادنى", "حد الطلب"),
    # opening stock: one lot per row (catalog import only). A medicine without a batch cannot be sold.
    "quantity": ("quantity", "qty", "opening quantity", "opening_quantity", "opening stock", "stock qty", "on hand",
                 "الكمية", "الكمية الافتتاحية", "رصيد افتتاحي", "الرصيد الافتتاحي", "الرصيد"),
    "expiry_date": ("expiry date", "expiry_date", "expiry", "expiration date", "expiration", "exp date", "exp", "exp.",
                    "تاريخ الصلاحية", "الصلاحية", "تاريخ الانتهاء", "انتهاء الصلاحية"),
    "batch_number": ("batch number", "batch_number", "batch", "batch no", "lot", "lot number", "lot no",
                     "رقم التشغيلة", "التشغيلة", "رقم الباتش", "الباتش"),
    "effective_date": ("effective date", "effective_date", "valid from", "date", "تاريخ السريان", "تاريخ التطبيق", "التاريخ"),
}

# Opening-stock columns: read by the catalog import only. A price list ignores them.
STOCK_FIELDS = ("quantity", "expiry_date", "batch_number")

CATALOG_FIELDS = tuple(f for f in HEADER_ALIASES if f not in ("old_official_price", "effective_date"))
PRICE_LIST_FIELDS = ("gtin", "barcode", "egs_code", "name_en", "name_ar", "strength", "dosage_form", "package_size",
                     "manufacturer", "official_price", "old_official_price", "effective_date")


@dataclass(frozen=True)
class ImportOptions:
    """What the owner chose for this run."""
    overwrite: bool = False                 # update master/local fields that already have a value
    generate_missing_barcodes: bool = False  # give rows without any barcode an in-store EAN-13
    allow_large_price_changes: bool = False  # apply price moves above max_price_change_pct
    max_price_change_pct: int = int(DEFAULT_LIMIT_PCT)  # the same 25% the medicine form enforces
    add_stock_to_existing: bool = False      # opening-stock columns also add a new batch to medicines that already exist
    max_rows: int = 50_000
