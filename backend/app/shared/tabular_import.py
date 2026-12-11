"""File bytes -> raw rows for the CSV/XLSX imports: one reader, each import passes its own vocabulary.

The catalog import and the contacts import read the same files: the size and type checks, the decoding, the
delimiter sniffing, the header scan and the blank-row skip are one piece of code. What differs is the
vocabulary - which header spellings are recognised, how a header is normalised, and the wording of a refusal -
so those come in as arguments.
"""
import csv
import hashlib
import io
import zipfile
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

MAX_FILE_BYTES = 10 * 1024 * 1024
HEADER_SCAN_ROWS = 15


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
    kind: str = "csv"


def file_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def alias_to_field(header_aliases: Mapping[str, tuple], normalize_header: Callable[[Any], str]) -> dict[str, str]:
    """normalized header -> canonical field. The first spelling of a field wins."""
    table: dict[str, str] = {}
    for canonical, aliases in header_aliases.items():
        for alias in aliases:
            table.setdefault(normalize_header(alias), canonical)
        table.setdefault(normalize_header(canonical), canonical)
    return table


def map_headers(cells: list, aliases: Mapping[str, str], normalize_header: Callable[[Any], str],
                clean: Callable[[Any], str]) -> tuple[dict[int, str], list[str]]:
    """column index -> canonical field. The first column for a field wins; later duplicates are ignored."""
    mapping: dict[int, str] = {}
    seen: set[str] = set()
    ignored: list[str] = []
    for i, cell in enumerate(cells):
        text = clean(cell)
        if not text:
            continue
        f = aliases.get(normalize_header(text))
        if f and f not in seen:
            mapping[i] = f
            seen.add(f)
        else:
            ignored.append(text)
    return mapping, ignored


def pick_header(grid: list[list], *, aliases: Mapping[str, str], normalize_header, clean,
                wording: Mapping[str, str], scan_rows: int = HEADER_SCAN_ROWS) -> tuple[int, dict[int, str], list[str]]:
    """The header is the first of the top rows that has at least two recognised columns (files often start with a title)."""
    for idx, row in enumerate(grid[:scan_rows]):
        mapping, ignored = map_headers(row, aliases, normalize_header, clean)
        if len(mapping) >= 2:
            return idx, mapping, ignored
    raise FileProblem("no_header", wording["no_header"])


def decode_csv(data: bytes, wording: Mapping[str, str]) -> str:
    for enc in ("utf-8-sig", "cp1256"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    raise FileProblem("bad_encoding", wording["bad_encoding"])


def read_csv_grid(data: bytes, *, max_rows: int, wording: Mapping[str, str],
                  scan_rows: int = HEADER_SCAN_ROWS) -> list[list]:
    text = decode_csv(data, wording)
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
            if len(grid) > max_rows + scan_rows + 1:
                raise FileProblem("too_many_rows", wording["too_many_rows"].format(max_rows=max_rows))
    except csv.Error:
        # bytes that decode but are not really CSV (NUL bytes, garbage): say it is unreadable, not a 500
        raise FileProblem("no_header", wording["unreadable_csv"])
    return grid


def read_xlsx_grid(data: bytes, *, max_rows: int, wording: Mapping[str, str],
                   scan_rows: int = HEADER_SCAN_ROWS) -> list[list]:
    try:
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except (zipfile.BadZipFile, KeyError, ValueError, OSError):
        raise FileProblem("bad_xlsx", wording["bad_xlsx"])
    try:
        ws = wb.worksheets[0] if wb.worksheets else None
        if ws is None:
            raise FileProblem("empty_file", wording["empty_workbook"])
        grid: list[list] = []
        for row in ws.iter_rows(values_only=True):
            grid.append(list(row))
            if len(grid) > max_rows + scan_rows + 1:
                raise FileProblem("too_many_rows", wording["too_many_rows"].format(max_rows=max_rows))
        return grid
    finally:
        wb.close()


def read_table(data: bytes, filename: str, *, aliases: Mapping[str, str], normalize_header, clean,
               wording: Mapping[str, str], max_rows: int, scan_rows: int = HEADER_SCAN_ROWS,
               with_kind: bool = True, table_cls: type | None = None) -> Table:
    """Parse the upload. Blank rows are skipped. `line` of each row is the original row number."""
    if not data:
        raise FileProblem("empty_file", wording["empty_file"])
    if len(data) > MAX_FILE_BYTES:
        raise FileProblem("too_large", wording["too_large"].format(mb=MAX_FILE_BYTES // (1024 * 1024)))
    name = (filename or "").lower()
    is_zip = data[:4] == b"PK\x03\x04"
    if name.endswith(".xls") and not is_zip:
        raise FileProblem("old_excel", wording["old_excel"])
    if name.endswith(".xlsx") or is_zip:
        grid, kind = read_xlsx_grid(data, max_rows=max_rows, wording=wording, scan_rows=scan_rows), "xlsx"
    elif name.endswith((".csv", ".txt", ".tsv")) or not name:
        grid, kind = read_csv_grid(data, max_rows=max_rows, wording=wording, scan_rows=scan_rows), "csv"
    else:
        raise FileProblem("unsupported_type", wording["unsupported_type"])
    header_idx, mapping, ignored = pick_header(grid, aliases=aliases, normalize_header=normalize_header,
                                               clean=clean, wording=wording, scan_rows=scan_rows)
    extra = {"kind": kind} if with_kind else {}
    table = (table_cls or Table)(columns=[mapping[i] for i in sorted(mapping)], ignored_headers=ignored,
                                 sha256=file_sha256(data), **extra)
    for offset, cells in enumerate(grid[header_idx + 1:], start=header_idx + 2):
        values = {f: (cells[i] if i < len(cells) else None) for i, f in mapping.items()}
        if all(clean(v) == "" for v in values.values()):
            continue
        table.rows.append(RawRow(line=offset, values=values))
    if not table.rows:
        raise FileProblem("no_rows", wording["no_rows"])
    return table
