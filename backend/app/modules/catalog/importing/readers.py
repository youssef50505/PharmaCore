"""File bytes -> raw rows. CSV (UTF-8 or Windows Arabic cp1256) and XLSX. No validation of values here."""
import csv
import hashlib
import io
import re
import zipfile
from dataclasses import dataclass, field
from typing import Any

from app.modules.catalog.importing.normalize import clean_text, normalize_header
from app.modules.catalog.importing.schema import HEADER_ALIASES

MAX_FILE_BYTES = 10 * 1024 * 1024
_HEADER_SCAN_ROWS = 15

# normalized alias -> canonical field
_ALIAS_TO_FIELD: dict[str, str] = {}
for _field, _aliases in HEADER_ALIASES.items():
    for _a in _aliases:
        _ALIAS_TO_FIELD.setdefault(normalize_header(_a), _field)
    _ALIAS_TO_FIELD.setdefault(normalize_header(_field), _field)


class FileProblem(ValueError):
    """The whole file cannot be read (wrong type, too big, no usable header). Becomes a 400 for the user."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class RawRow:
    line: int                      # the row number the user sees in Excel / a text editor (header is usually 1)
    values: dict[str, Any]         # canonical field -> raw cell


@dataclass
class Table:
    rows: list[RawRow] = field(default_factory=list)
    columns: list[str] = field(default_factory=list)          # canonical fields found, in file order
    ignored_headers: list[str] = field(default_factory=list)  # headers we did not recognise
    sha256: str = ""
    rows_fingerprint: str = ""                                 # identity of the rows, whatever the bytes looked like
    kind: str = "csv"


def file_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# "12.50" -> "12.5", "12.00" -> "12": the same number typed by a spreadsheet in another format. Only zeros after the
# decimal point go; the value never changes, so 12.5 and 12.6 stay different.
_TRAILING_ZEROS = re.compile(r"^(-?\d+)\.(\d*?)0+$")
_CELL_SEP = "\x1f"


def _cell_identity(value) -> str:
    """One cell as the fingerprint sees it.

    What a spreadsheet changes on its own is normalised away: line endings never reach here (the reader splits the
    rows), spaces are collapsed and trimmed by clean_text, and a decimal is read without its trailing zeros. What a
    person means is kept: a price, a quantity, a name, an expiry date all stay as written, so a real edit still
    reads as a different file."""
    text = clean_text(value)
    m = _TRAILING_ZEROS.match(text)
    if m:
        text = f"{m.group(1)}.{m.group(2)}".rstrip(".")
    return text


def rows_fingerprint(rows: list[RawRow]) -> str:
    """Identity of the data, not of the bytes: the same rows re-exported with other line endings, spacing, quoting or
    decimal formatting hash the same, while a changed price or quantity does not.

    Row order and column order are normalised away (both are the spreadsheet's choice, not the owner's), and only the
    columns the import actually reads take part. `line` is left out: it moves when a blank row is added above."""
    lines = sorted(_CELL_SEP.join(_cell_identity(v) for _, v in sorted(r.values.items())) for r in rows)
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def _map_headers(cells: list) -> tuple[dict[int, str], list[str]]:
    """column index -> canonical field. The first column for a field wins; later duplicates are ignored."""
    mapping: dict[int, str] = {}
    seen: set[str] = set()
    ignored: list[str] = []
    for i, cell in enumerate(cells):
        text = clean_text(cell)
        if not text:
            continue
        f = _ALIAS_TO_FIELD.get(normalize_header(text))
        if f and f not in seen:
            mapping[i] = f
            seen.add(f)
        else:
            ignored.append(text)
    return mapping, ignored


def _pick_header(grid: list[list]) -> tuple[int, dict[int, str], list[str]]:
    """The header is the first of the top rows that has at least two recognised columns (files often start with a title)."""
    best = None
    for idx, row in enumerate(grid[:_HEADER_SCAN_ROWS]):
        mapping, ignored = _map_headers(row)
        if len(mapping) >= 2 and best is None:
            best = (idx, mapping, ignored)
    if best is None:
        raise FileProblem("no_header", "Could not find a header row. Use column names such as barcode, name_en, name_ar, public price.")
    return best


def _decode_csv(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp1256"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    raise FileProblem("bad_encoding", "The file is not UTF-8 or Windows Arabic (cp1256). Save it as CSV UTF-8 from Excel.")


def _read_csv(data: bytes, max_rows: int) -> list[list]:
    text = _decode_csv(data)
    sample = text[:8192]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        delim = dialect.delimiter
    except csv.Error:
        delim = ","
    csv.field_size_limit(1_000_000)
    grid: list[list] = []
    try:
        for rec in csv.reader(io.StringIO(text, newline=""), delimiter=delim):
            grid.append(rec)
            if len(grid) > max_rows + _HEADER_SCAN_ROWS + 1:
                raise FileProblem("too_many_rows", f"The file has more than {max_rows} rows. Split it into smaller files.")
    except csv.Error:
        # bytes that decode but are not really CSV (NUL bytes, garbage): say it is unreadable, not a 500
        raise FileProblem("no_header", "Could not find a header row. Use column names such as barcode, name_en, name_ar, public price.")
    return grid


def _read_xlsx(data: bytes, max_rows: int) -> list[list]:
    try:
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except (zipfile.BadZipFile, KeyError, ValueError, OSError):
        raise FileProblem("bad_xlsx", "The file is not a valid .xlsx workbook.")
    try:
        ws = wb.worksheets[0] if wb.worksheets else None
        if ws is None:
            raise FileProblem("empty_file", "The workbook has no sheets.")
        grid: list[list] = []
        for row in ws.iter_rows(values_only=True):
            grid.append(list(row))
            if len(grid) > max_rows + _HEADER_SCAN_ROWS + 1:
                raise FileProblem("too_many_rows", f"The file has more than {max_rows} rows. Split it into smaller files.")
        return grid
    finally:
        wb.close()


def read_table(data: bytes, filename: str, max_rows: int = 50_000) -> Table:
    """Parse the upload. Blank rows are skipped. `line` of each row is the original row number."""
    if not data:
        raise FileProblem("empty_file", "The file is empty.")
    if len(data) > MAX_FILE_BYTES:
        raise FileProblem("too_large", f"The file is larger than {MAX_FILE_BYTES // (1024 * 1024)} MB.")
    name = (filename or "").lower()
    is_zip = data[:4] == b"PK\x03\x04"
    if name.endswith(".xls") and not is_zip:
        raise FileProblem("old_excel", "Old .xls files are not supported. In Excel choose Save As > .xlsx or CSV UTF-8.")
    if name.endswith(".xlsx") or is_zip:
        grid, kind = _read_xlsx(data, max_rows), "xlsx"
    elif name.endswith((".csv", ".txt", ".tsv")) or not name:
        grid, kind = _read_csv(data, max_rows), "csv"
    else:
        raise FileProblem("unsupported_type", "Upload a .csv or .xlsx file.")
    header_idx, mapping, ignored = _pick_header(grid)
    table = Table(columns=[mapping[i] for i in sorted(mapping)], ignored_headers=ignored, sha256=file_sha256(data), kind=kind)
    for offset, cells in enumerate(grid[header_idx + 1:], start=header_idx + 2):
        values = {f: (cells[i] if i < len(cells) else None) for i, f in mapping.items()}
        if all(clean_text(v) == "" for v in values.values()):
            continue
        table.rows.append(RawRow(line=offset, values=values))
    if not table.rows:
        raise FileProblem("no_rows", "The file has a header but no data rows.")
    table.rows_fingerprint = rows_fingerprint(table.rows)
    return table
