"""File bytes -> raw rows. CSV (UTF-8 or Windows Arabic cp1256) and XLSX. No validation of values here."""
from app.modules.catalog.importing.normalize import clean_text, normalize_header
from app.modules.catalog.importing.schema import HEADER_ALIASES
from app.shared.tabular_import import (  # noqa: F401  (the reader moved to shared; these names stay importable here)
    HEADER_SCAN_ROWS,
    MAX_FILE_BYTES,
    FileProblem,
    RawRow,
    Table,
    alias_to_field,
    file_sha256,
)
from app.shared.tabular_import import read_table as read_raw_table

MAX_ROWS = 50_000

# normalized alias -> canonical field
_ALIAS_TO_FIELD: dict[str, str] = alias_to_field(HEADER_ALIASES, normalize_header)

_WORDING = {
    "bad_encoding": "The file is not UTF-8 or Windows Arabic (cp1256). Save it as CSV UTF-8 from Excel.",
    "unreadable_csv": "Could not find a header row. Use column names such as barcode, name_en, name_ar, public price.",
    "no_header": "Could not find a header row. Use column names such as barcode, name_en, name_ar, public price.",
    "old_excel": "Old .xls files are not supported. In Excel choose Save As > .xlsx or CSV UTF-8.",
    "unsupported_type": "Upload a .csv or .xlsx file.",
    "empty_file": "The file is empty.",
    "too_large": "The file is larger than {mb} MB.",
    "too_many_rows": "The file has more than {max_rows} rows. Split it into smaller files.",
    "bad_xlsx": "The file is not a valid .xlsx workbook.",
    "empty_workbook": "The workbook has no sheets.",
    "no_rows": "The file has a header but no data rows.",
}


def read_table(data: bytes, filename: str, max_rows: int = MAX_ROWS) -> Table:
    """Parse the upload. Blank rows are skipped. `line` of each row is the original row number."""
    return read_raw_table(data, filename, aliases=_ALIAS_TO_FIELD, normalize_header=normalize_header,
                          clean=clean_text, wording=_WORDING, max_rows=max_rows)
