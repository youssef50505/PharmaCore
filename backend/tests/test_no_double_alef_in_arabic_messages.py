"""Arabic messages must not glue a preposition to a word that already carries the article.

«بال» + «القرص» reads «بالالقرص» on screen, and that is what the POS showed a cashier on every unit
mismatch until #2368: the constant held the article and the message added the preposition in front of it.
The scanner below is the guard. Its self-test runs first, because a pattern that silently stops matching
would otherwise pass this file by finding nothing.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ROOTS = (ROOT / "backend" / "app", ROOT / "frontend" / "src")
EXTS = {".py", ".ts", ".tsx", ".js", ".jsx", ".json", ".md"}
SKIP = ("node_modules", "/dist/", "/build/", "/.git/", "/migrations/", ".lock")

# A preposition that already ends in the article, glued to a word that starts with it.
DOUBLED = [
    (r"بالال[\u0600-\u06FF]+", "بال + ال"),
    (r"كالال[\u0600-\u06FF]+", "كال + ال"),
    (r"فالال[\u0600-\u06FF]+", "فال + ال"),
    (r"والال[\u0600-\u06FF]+", "وال + ال"),
    (r"لللال[\u0600-\u06FF]+", "لل + ال"),
    (r"من الال[\u0600-\u06FF]+", "من ال + ال"),
    (r"(?:إلى|الى) الال[\u0600-\u06FF]+", "إلى ال + ال"),
    (r"على الال[\u0600-\u06FF]+", "على ال + ال"),
    (r"عن الال[\u0600-\u06FF]+", "عن ال + ال"),
    (r"في الال[\u0600-\u06FF]+", "في ال + ال"),
    (r"إلى لل[\u0600-\u06FF]+", "إلى + لل"),
]
# The same bug written as a template: the article arrives with the interpolated value (#2368 was this shape).
COMPOSED = [(r"بال\{", "بال + {" ), (r"بال\$\{", "بال + ${")]


def _scan_text(text, patterns):
    hits = []
    for i, line in enumerate(text.splitlines(), 1):
        for pattern, label in patterns:
            for found in re.finditer(pattern, line):
                hits.append((i, label, found.group(0)))
    return hits


def _scan_tree(patterns):
    hits = []
    for root in ROOTS:
        if not root.exists():
            continue
        for path in sorted(root.rglob("*")):
            if path.suffix not in EXTS or not path.is_file():
                continue
            if any(skip in str(path) + "/" for skip in SKIP):
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            for line, label, match in _scan_text(text, patterns):
                hits.append(f"{path.relative_to(ROOT)}:{line} [{label}] {match}")
    return hits


def test_the_scanner_sees_the_shape_it_exists_for():
    assert _scan_text("R2: الصنف ده مبيتباعش بالالقرص.", DOUBLED)
    assert _scan_text("اتصل بالالعميل الأول.", DOUBLED)
    assert _scan_text("الصنف ده مبيتباعش بال{_UNIT_AR[unit]}", COMPOSED)
    assert _scan_text("`مبيتباعش بال${unit}`", COMPOSED)


def test_the_scanner_leaves_correct_arabic_alone():
    assert _scan_text("الالتزام بالضريبة مطلوب.", DOUBLED) == []
    assert _scan_text("الصنف ده مبيتباعش بالقرص، اتباعه بالعلبة.", DOUBLED) == []
    assert _scan_text("اتباعه بالعلبة أو بالشريط.", DOUBLED) == []


def test_no_arabic_message_doubles_the_article():
    hits = _scan_tree(DOUBLED)
    assert not hits, "رسالة عربية مكرّرة «ال»:\n" + "\n".join(hits)


def test_no_message_composes_a_preposition_with_an_article_value():
    hits = _scan_tree(COMPOSED)
    assert not hits, "«بال» ملزوقة بقيمة متغيّرة — القيمة ممكن تكون فيها «ال» أصلاً:\n" + "\n".join(hits)
