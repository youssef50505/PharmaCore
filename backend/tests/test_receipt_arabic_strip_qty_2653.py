"""The Arabic receipt prints the strip line in Arabic, and every money cell the way the paper reads.

A strip sale prints the tablet count beside the strip - `sold_unit_qty` hands back "1 strip (12 tablets)" - and
`_qty_ar` looked the whole remainder after the first space up in its unit map. "strip (12 tablets)" is in no map, so
the cell came back in English on a paper whose every other line was Arabic (#2653).

These tests read the text the page draws, out of the PDF bytes, in the order the page draws it: the cell the reader
sees, not a helper's return value. A page is laid out right to left here, so the first word of a cell is drawn
last - at the reading edge, where an Arabic reader meets it. No `pdftotext` is needed, so the assertions run in the
CI image too.
"""
import base64
import os
import re
import sys
import tempfile
import unittest
import zlib
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_strip_ar_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'strip.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Sale, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

# the unit words that must never reach an Arabic paper
LATIN_UNITS = ("strip", "strips", "tablet", "tablets", "box", "boxes")


def _objects(pdf: bytes) -> dict:
    """object number -> (dictionary text, decompressed stream or None)."""
    out = {}
    for match in re.finditer(rb"(\d+) 0 obj\b", pdf):
        num = int(match.group(1))
        end = pdf.find(b"endobj", match.end())
        chunk = pdf[match.end():end if end > 0 else len(pdf)]
        head = re.search(rb"stream\r?\n", chunk)
        dic, stream = chunk, None
        if head:
            dic = chunk[:head.start()]
            raw = chunk[head.end():]
            cut = raw.find(b"endstream")
            if cut >= 0:
                raw = raw[:cut]
            raw = raw.rstrip(b"\r\n")
            try:
                if b"ASCII85Decode" in dic:
                    raw = base64.a85decode(raw.strip(), adobe=True)
                if b"FlateDecode" in dic:
                    raw = zlib.decompress(raw)
                stream = raw
            except Exception:
                stream = None
        out[num] = (dic, stream)
    return out


def _fonts(objs: dict) -> dict:
    """resource name -> (code table, code width) from each font's own ToUnicode map."""
    fonts = {}
    for _num, (dic, _stream) in objs.items():
        name = re.search(rb"/Name\s*/(\S+)", dic)
        to_unicode = re.search(rb"/ToUnicode\s+(\d+) 0 R", dic)
        if not name or not to_unicode:
            continue
        cmap = objs.get(int(to_unicode.group(1)))
        if not cmap or not cmap[1]:
            continue
        table, width = {}, 1
        for block in re.findall(r"beginbfchar(.*?)endbfchar", cmap[1].decode("latin-1"), re.S):
            for src, dst in re.findall(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", block):
                table[int(src, 16)] = bytes.fromhex(dst).decode("utf-16-be", "replace")
                width = max(width, len(src) // 2)
        fonts[name.group(1).decode()] = (table, width)
    return fonts


_ESCAPES = {"n": "\n", "r": "\r", "t": "\t", "b": "\b", "f": "\f", "(": "(", ")": ")", "\\": "\\"}


def _literal(raw: str) -> bytes:
    """The bytes of a PDF literal string, its escapes resolved."""
    out, i = bytearray(), 0
    while i < len(raw):
        char = raw[i]
        if char == "\\" and i + 1 < len(raw):
            nxt = raw[i + 1]
            if nxt in _ESCAPES:
                out += _ESCAPES[nxt].encode("latin-1")
                i += 2
            elif nxt in "01234567":
                octal = re.match(r"[0-7]{1,3}", raw[i + 1:])
                out.append(int(octal.group(), 8) & 0xFF)
                i += 1 + len(octal.group())
            elif nxt in "\r\n":
                i += 2
            else:
                out += nxt.encode("latin-1")
                i += 2
        else:
            out += char.encode("latin-1")
            i += 1
    return bytes(out)


def _shown_strings(content: str):
    """(bytes, font name) for every string a text operator shows, in the order the page shows it."""
    tokens, i, font = [], 0, None
    while i < len(content):
        char = content[i]
        if char == "(":
            depth, j = 1, i + 1
            while j < len(content) and depth:
                if content[j] == "\\":
                    j += 2
                    continue
                if content[j] == "(":
                    depth += 1
                elif content[j] == ")":
                    depth -= 1
                j += 1
            tokens.append((_literal(content[i + 1:j - 1]), font))
            i = j
        elif char == "<" and content[i:i + 2] != "<<":
            end = content.find(">", i)
            tokens.append((bytes.fromhex(re.sub(r"\s+", "", content[i + 1:end])), font))
            i = end + 1
        elif char == "/":
            match = re.match(r"/([^\s/\[\]()<>]+)\s+[\d.]+\s+Tf", content[i:])
            if match:
                font = match.group(1)
                i += match.end()
            else:
                i += 1
        else:
            i += 1
    return tokens


def drawn_text(pdf: bytes) -> list:
    """Every string the page draws, in the order it draws them: left to right, one entry per run."""
    objs = _objects(pdf)
    fonts = _fonts(objs)
    content = ""
    for _num, (_dic, stream) in objs.items():
        if not stream:
            continue
        text = stream.decode("latin-1")
        if " Tj" in text or "TJ" in text:
            content = text
    runs = []
    for data, font in _shown_strings(content):
        table, width = fonts.get(font, ({}, 1))
        runs.append("".join(table.get(int.from_bytes(data[k:k + width], "big"), "")
                            for k in range(0, len(data), width)))
    return runs


def login(client, user, password):
    response = client.post("/api/auth/login", json={"username": user, "password": password})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


class ArabicStripQuantity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            # 2 strips of 12 tablets in a box at 36.50: one strip is 18.25, a tablet is 1.52
            med = Medicine(name_en="Antinal 200mg", name_ar="أنتينال", barcode="STRIP-AR-1",
                           strips_per_box=2, tablets_per_strip=12, purchase_price=20, selling_price=36.50)
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="B2622-M1", quantity=20,
                                 loose_units=0, initial_quantity=20, purchase_price=20, selling_price=36.50,
                                 expiry_date=clock.today() + timedelta(days=500), status="active"))
            db.commit()
            cls.med_id = med.id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login(cls.c, "admin", "admin123")
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 500}).status_code == 200
        # the bill of #2653: one line of 1 strip (12 tablets) and one of 3 loose tablets
        response = cls.c.post("/api/sales", headers=cls.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 100,
            "items": [{"medicine_id": cls.med_id, "quantity": 1, "unit": "strip"},
                      {"medicine_id": cls.med_id, "quantity": 3, "unit": "tablet"}]})
        assert response.status_code == 200, response.text
        cls.sale_id = response.json()["id"]
        with SessionLocal() as db:
            cls.total = Decimal(str(db.query(Sale).filter(Sale.id == cls.sale_id).one().total_amount))

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def paper(self, lang: str) -> list:
        response = self.c.get(f"/api/sales/{self.sale_id}/receipt/pdf?lang={lang}", headers=self.h)
        self.assertEqual(response.status_code, 200, response.text)
        runs = drawn_text(response.content)
        self.assertTrue(runs, "the paper draws no text at all")
        return runs

    def test_the_arabic_paper_prints_the_strip_line_in_arabic(self):
        """The cell the reader sees is "1 شريط (12 قرص)"; the page draws it right to left, so the run reads
        "(قرص 12) شريط 1" with the count at the reading edge. Before the fix the run was "1 strip (12 tablets)"."""
        runs = self.paper("ar")
        self.assertIn("(صرق 12) طيرش 1", runs,
                      "the Arabic paper does not print the strip line as 1 شريط (12 قرص)")
        for run in runs:
            for word in LATIN_UNITS:
                self.assertNotIn(word, run.lower(), f"an English unit word reached the Arabic paper: {run!r}")

    def test_the_arabic_quantity_and_total_cells_put_the_number_at_the_reading_edge(self):
        """An Arabic reader meets the last word of a run first. On the quantity cell that has to be the count, and
        on the TOTAL row the amount with the currency after it - never "ج.م" before the figure it belongs to."""
        runs = self.paper("ar")
        self.assertIn("صرق 3", runs, "the 3-tablet line does not print as 3 قرص with the count at the edge")
        total = f"{self.total:.2f}"
        self.assertIn(f"م.ج {total}", runs,
                      f"the TOTAL row does not put {total} at the reading edge with ج.م after it")

    def test_the_english_paper_is_unchanged(self):
        """The rows are shared, so the English slip pins the same sale as it printed before: the strip line in
        English words and the amount before the currency."""
        runs = self.paper("en")
        self.assertIn("1 strip (12 tablets)", runs)
        self.assertIn("3 tablets", runs)
        self.assertIn(f"{self.total:.2f} EGP", runs)


if __name__ == "__main__":
    unittest.main()
