"""Rows of one file that describe the same product are merged. Rows that disagree are a conflict, never a silent pick."""
from dataclasses import dataclass, field

from app.modules.catalog.importing import normalize as N
from app.modules.catalog.importing.validation import CleanRow, Issue

_TEXT_FIELDS = {"name_en", "name_ar", "brand_name", "active_ingredient", "category", "manufacturer", "dosage_form",
                "strength", "package_size", "storage_requirements"}


@dataclass
class Candidate:
    """One product after in-file merging. `lines` are the file rows it came from."""
    lines: list
    data: dict
    issues: list = field(default_factory=list)
    columns_present: frozenset = frozenset()
    conflict: str = ""   # non-empty: the rows disagree, this text says how (English fallback for the API)
    conflict_fields: list = field(default_factory=list)  # [{"field": f, "values": [a, b]}]: the same clash, as data
    lots: list = field(default_factory=list)   # opening-stock lots (quantity, expiry, batch): one per file row, never merged

    def label(self) -> str:
        d = self.data
        return d.get("name_en") or d.get("name_ar") or d.get("gtin") or d.get("barcode") or f"row {self.lines[0]}"


def _text(v) -> str:
    """The value as the report shows it, whatever type the parser produced."""
    return "" if v is None else (str(v) if not isinstance(v, (int, float)) else str(v))


def _same(f: str, a, b) -> bool:
    if f in _TEXT_FIELDS:
        if f == "strength":
            return N.normalize_strength(a) == N.normalize_strength(b)
        return N.name_key(a) == N.name_key(b)
    return a == b


def _keys(row: CleanRow) -> list:
    d = row.data
    keys = []
    for f in ("gtin", "barcode", "egs_code"):
        if f in d:
            keys.append((f, d[f]))
    if not keys:
        pk = N.product_key(d.get("name_en", ""), d.get("name_ar", ""), d.get("strength", ""), d.get("dosage_form", ""),
                           d.get("package_size", ""), d.get("manufacturer", ""))
        if pk:
            keys.append(("key", pk))
    return keys


def merge_rows(rows: list[CleanRow]) -> list[Candidate]:
    """Connected rows (sharing a GTIN, barcode or EGS code, or for id-less rows the same product key) become one candidate."""
    parent = list(range(len(rows)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    seen: dict = {}
    for i, r in enumerate(rows):
        for k in _keys(r):
            if k in seen:
                parent[find(i)] = find(seen[k])
            else:
                seen[k] = i
    groups: dict[int, list[int]] = {}
    for i in range(len(rows)):
        groups.setdefault(find(i), []).append(i)

    out: list[Candidate] = []
    for idxs in sorted(groups.values(), key=lambda g: g[0]):
        members = [rows[i] for i in idxs]
        cand = Candidate(lines=[m.line for m in members], data={}, columns_present=frozenset().union(*(m.columns_present for m in members)))
        for m in members:
            cand.issues.extend(m.issues)
        clash = []
        for m in members:
            for f, val in m.data.items():
                if f == "lot":
                    cand.lots.append(val)
                    continue
                if f not in cand.data:
                    cand.data[f] = val
                elif not _same(f, cand.data[f], val):
                    clash.append(f"{f}: '{cand.data[f]}' vs '{val}'")
                    cand.conflict_fields.append({"field": f, "values": [_text(cand.data[f]), _text(val)]})
        if len(members) > 1:
            if clash:
                cand.conflict = "Rows " + ", ".join(map(str, cand.lines)) + " are the same product but disagree (" + "; ".join(clash[:4]) + ")."
            else:
                cand.issues.append(Issue("duplicate_in_file", "", "Rows " + ", ".join(map(str, cand.lines)) + " are the same product: merged into one.", "warning"))
        out.append(cand)
    return out
