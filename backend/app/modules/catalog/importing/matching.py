"""Which existing medicine is this row? Identifiers first (GTIN, barcode, EGS code), product key last."""
from dataclasses import dataclass
from decimal import Decimal
from typing import Optional

from app.modules.catalog.importing import normalize as N


@dataclass
class MedSnap:
    """What the matcher and planner need to know about a stored medicine (no ORM object, so planning is testable)."""
    id: int
    name_en: str = ""
    name_ar: str = ""
    brand_name: str = ""
    active_ingredient: str = ""
    barcode: str = ""
    gtin: str = ""
    egs_code: str = ""
    category: str = ""
    manufacturer: str = ""
    dosage_form: str = ""
    strength: str = ""
    package_size: str = ""
    strips_per_box: int = 1
    tablets_per_strip: int = 1
    requires_prescription: bool = False
    storage_requirements: str = ""
    purchase_price: Decimal = Decimal("0")
    selling_price: Decimal = Decimal("0")
    official_price: Optional[Decimal] = None
    min_stock: int = 15
    is_active: bool = True
    holds_stock: bool = False     # a batch still holds tablets, so the pack under it cannot be re-cut (#1477)

    @property
    def gtin_effective(self) -> str:
        return N.effective_gtin(self.gtin, self.barcode)

    @property
    def key(self) -> str:
        return N.product_key(self.name_en, self.name_ar, self.strength, self.dosage_form, self.package_size, self.manufacturer)


@dataclass
class Match:
    status: str                 # "match", "none", "conflict"
    medicine: Optional[MedSnap] = None
    via: str = ""               # gtin | barcode | egs_code | name
    reason: str = ""            # conflict explanation


def _ref(m: MedSnap) -> str:
    return f"medicine #{m.id}" if m.id > 0 else "an earlier row of this file"


class MedicineIndex:
    def __init__(self, meds: list[MedSnap]):
        self.by_id = {m.id: m for m in meds}
        self.gtin: dict[str, list[int]] = {}
        self.barcode: dict[str, list[int]] = {}
        self.egs: dict[str, list[int]] = {}
        self.key: dict[str, list[int]] = {}
        self.barcodes_taken: set[str] = set()
        for m in meds:
            self._add(m)

    def _add(self, m: MedSnap):
        if m.gtin_effective:
            self.gtin.setdefault(m.gtin_effective, []).append(m.id)
        if m.barcode:
            self.barcode.setdefault(m.barcode, []).append(m.id)
            self.barcodes_taken.add(m.barcode)
        if m.egs_code:
            self.egs.setdefault(m.egs_code.upper(), []).append(m.id)
        if m.key:
            self.key.setdefault(m.key, []).append(m.id)

    def add_new(self, m: MedSnap):
        """A medicine this run is about to create, so later rows of the same run see it."""
        self.by_id[m.id] = m
        self._add(m)

    def find(self, data: dict) -> Match:
        hits: dict[str, set[int]] = {}
        gtin = data.get("gtin", "")
        barcode = data.get("barcode", "")
        egs = data.get("egs_code", "")
        if gtin and gtin in self.gtin:
            hits["gtin"] = set(self.gtin[gtin])
        if barcode and barcode in self.barcode:
            hits["barcode"] = set(self.barcode[barcode])
        if egs and egs in self.egs:
            hits["egs_code"] = set(self.egs[egs])
        if hits:
            ids = set().union(*hits.values())
            if len(ids) > 1:
                names = ", ".join(f"#{i}" for i in sorted(ids))
                return Match("conflict", reason=f"The codes in this row point to different medicines ({names}).")
            m = self.by_id[next(iter(ids))]
            clash = self._identifier_clash(data, m)
            if clash:
                return Match("conflict", reason=clash)
            return Match("match", m, via=next(iter(hits)))
        # No identifier matched. A row with no identifiers at all is matched by product key.
        pk = N.product_key(data.get("name_en", ""), data.get("name_ar", ""), data.get("strength", ""),
                           data.get("dosage_form", ""), data.get("package_size", ""), data.get("manufacturer", ""))
        if pk and pk in self.key:
            ids = self.key[pk]
            if len(ids) > 1:
                return Match("conflict", reason=f"{len(ids)} medicines share this name, strength, form, pack and maker: cannot tell which one.")
            m = self.by_id[ids[0]]
            clash = self._identifier_clash(data, m, by_name=True)
            if clash:
                return Match("conflict", reason=clash)
            return Match("match", m, via="name")
        return Match("none")

    @staticmethod
    def _identifier_clash(data: dict, m: MedSnap, by_name: bool = False) -> str:
        """Same product by name or by one code, but another code says it is a different product."""
        gtin = data.get("gtin", "")
        if gtin and m.gtin_effective and gtin != m.gtin_effective:
            return f"GTIN {gtin} differs from the GTIN of {_ref(m)} ({m.gtin_effective})."
        barcode = data.get("barcode", "")
        if barcode and m.barcode and barcode != m.barcode and by_name:
            return f"Same product as {_ref(m)} by name but the barcode differs ({barcode} vs {m.barcode}): possible duplicate, check by hand."
        egs = data.get("egs_code", "")
        if egs and m.egs_code and egs.upper() != m.egs_code.upper():
            return f"EGS code {egs} differs from the EGS code of {_ref(m)} ({m.egs_code})."
        return ""
