"""Generate the database ERD from the SQLAlchemy models.

Writes:
  docs/database-erd.dot          Graphviz source of the full diagram
  docs/erd/<area>.png            one readable image per area
  docs/database-erd.md           the page itself: images, Mermaid, FK/unique/index tables, plain words

Run from backend/ with the backend dependencies installed:

    cd backend && python ../scripts/erd.py
"""
from __future__ import annotations

import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "backend"))
os.environ.setdefault("DATABASE_URL", "sqlite:///" + os.path.join("/tmp", "erd-build.db"))

from app.core.database import Base  # noqa: E402
import app.models  # noqa: F401,E402

AREAS = [
    ("auth-users", "المستخدمين والإعدادات", ["users", "login_throttle", "system_settings", "salary_history"]),
    ("staff-shifts-payroll", "الموظفين والشيفتات والرواتب",
     ["attendance", "work_sessions", "shifts", "shift_members", "shift_handovers", "cash_out_requests",
      "leaves", "rota_entries", "employee_advances", "advance_installments", "payroll_bonuses",
      "payroll_month_locks"]),
    ("pos-sales", "نقطة البيع والمبيعات", ["sales", "sale_items", "customers", "drivers"]),
    ("inventory-purchasing", "المخزون والمشتريات والموردين",
     ["medicines", "medicine_batches", "medicine_images", "stock_movements", "stock_transfers",
      "purchase_orders", "purchase_order_items", "suppliers", "supplier_payments", "supplier_credit_notes"]),
    ("finance", "المالية", ["expenses"]),
    ("audit-notifications", "التدقيق والإشعارات", ["audit_logs", "notifications", "sequence_counters"]),
]


def describe():
    tables = []
    for table in Base.metadata.sorted_tables:
        cols = []
        for c in table.columns:
            fks = [{"target": fk.target_fullname, "ondelete": fk.ondelete} for fk in c.foreign_keys]
            cols.append({"name": c.name, "type": str(c.type), "pk": c.primary_key,
                         "fk": fks, "unique": bool(c.unique)})
        uniques = [[col.name for col in con.columns] for con in table.constraints
                   if con.__class__.__name__ == "UniqueConstraint"]
        idx = sorted(
            [{"name": i.name, "cols": [c.name for c in i.columns], "unique": bool(i.unique)}
             for i in table.indexes],
            key=lambda d: d["name"] or "",
        )
        tables.append({"table": table.name, "columns": cols, "unique": uniques, "indexes": idx})
    return tables


def node(tab):
    rows = []
    for c in tab["columns"]:
        mark = " PK" if c["pk"] else (" FK" if c["fk"] else "")
        rows.append('<tr><td align="left">%s%s</td><td align="left">%s</td></tr>'
                    % (c["name"], mark, c["type"][:20]))
    return ('<<table border="0" cellborder="1" cellspacing="0" cellpadding="3">'
            '<tr><td colspan="2" bgcolor="#e5e7eb"><b>%s</b></td></tr>%s</table>>'
            % (tab["table"], "".join(rows)))


def build(tables, by, title, only=None):
    lines = ['digraph G {',
             '  graph [fontname="Helvetica", rankdir=LR, nodesep=0.4, ranksep=1.0, bgcolor="white",'
             ' labelloc="t", label="%s", fontsize=18];' % title,
             '  node [shape=plaintext, fontname="Helvetica", fontsize=11];',
             '  edge [fontname="Helvetica", fontsize=9, color="#4b5563", arrowsize=0.8];']
    scope = [t["table"] for t in tables if only is None or t["table"] in only]
    for t in scope:
        lines.append('  "%s" [label=%s];' % (t, node(by[t])))
    for t in scope:
        for c in by[t]["columns"]:
            for fk in c["fk"]:
                target = fk["target"].split(".")[0]
                if target in scope:
                    lines.append('  "%s" -> "%s" [label="%s / %s"];'
                                 % (t, target, c["name"], fk["ondelete"] or "NO ACTION"))
    lines.append("}")
    return "\n".join(lines)


def main():
    tables = describe()
    by = {t["table"]: t for t in tables}
    os.makedirs(os.path.join(ROOT, "docs", "erd"), exist_ok=True)

    full = build(tables, by, "PharmaCore database")
    open(os.path.join(ROOT, "docs", "database-erd.dot"), "w", encoding="utf-8").write(full)
    for area, _title, tabs in AREAS:
        dot = build(tables, by, area, only=tabs)
        dot_path = os.path.join("/tmp", "erd-%s.dot" % area)
        open(dot_path, "w", encoding="utf-8").write(dot)
        subprocess.run(["dot", "-Tpng", "-Gdpi=100", dot_path,
                        "-o", os.path.join(ROOT, "docs", "erd", "%s.png" % area)], check=True)

    fk_rows = [(t["table"], c["name"], fk["target"], fk["ondelete"] or "NO ACTION")
               for t in tables for c in t["columns"] for fk in c["fk"]]
    uniq_rows = [(t["table"], ", ".join(u)) for t in tables for u in t["unique"]]
    idx_rows = [(t["table"], i["name"], ", ".join(i["cols"]), "unique" if i["unique"] else "")
                for t in tables for i in t["indexes"]]
    no_fk = [(t["table"], c["name"]) for t in tables for c in t["columns"]
             if not c["fk"] and (c["name"].endswith("_id") or c["name"].endswith("_by"))
             and c["name"] != "id"]

    md = []
    md.append("# قاعدة البيانات: ERD والعلاقات (Database ERD and relations)\n")
    md.append("كل اللي هنا متولّد من `backend/app/models.py` بالأمر `python scripts/erd.py`، مش مرسوم بالإيد، "
              "فلو موديل اتغيّر شغّل الأمر تاني وهيتحدّث الـ dot والصور والجداول.\n")
    md.append("عدد الجداول **%d**، علاقات FK **%d**، قيود unique **%d**، فهارس صريحة **%d**.\n"
              % (len(tables), len(fk_rows), len(uniq_rows), len(idx_rows)))
    md.append("## الصور حسب المنطقة\n")
    for area, title, _tabs in AREAS:
        md.append("### %s\n" % title)
        md.append("![%s](erd/%s.png)\n" % (title, area))
    md.append("## Mermaid\n")
    md.append("```mermaid")
    md.append("erDiagram")
    for t in tables:
        for c in t["columns"]:
            for fk in c["fk"]:
                target = fk["target"].split(".")[0]
                if target in by:
                    md.append('  %s ||--o{ %s : "%s"' % (target, t["table"], c["name"]))
    md.append("```\n")
    md.append("## علاقات FK وسلوك الحذف\n")
    md.append("| Table | Column | References | ON DELETE |")
    md.append("| --- | --- | --- | --- |")
    for r in fk_rows:
        md.append("| " + " | ".join(r) + " |")
    md.append("\n## قيود unique\n")
    md.append("| Table | Columns |")
    md.append("| --- | --- |")
    for r in uniq_rows:
        md.append("| " + " | ".join(r) + " |")
    md.append("\n## الفهارس الصريحة\n")
    md.append("| Table | Index | Columns | Kind |")
    md.append("| --- | --- | --- | --- |")
    for r in idx_rows:
        md.append("| " + " | ".join(r) + " |")
    md.append("\n## أعمدة بتشاور على صفوف من غير FK\n")
    md.append("الأعمدة دي شكلها مفتاح أجنبي بس مش معرّفة `ForeignKey`، فقاعدة البيانات مش هتمنع صف يتيم فيها:\n")
    md.append("| Table | Column |")
    md.append("| --- | --- |")
    for r in no_fk:
        md.append("| " + " | ".join(r) + " |")
    md.append("""
## العلاقات بالكلام

- **الفرع (branches) هو محور العزل**: المستخدم والشيفت والبيعة والمصروف وأمر الشراء وحركة المخزون كلهم بيشاوروا
  على فرع، والسيرفر بيفلتر بالفرع لكل دور غير المالك مش الواجهة بس.
- **المستخدم (users)** هو الموظف: فرع، دور، `weekly_off`. كل عملية بتتسجل بمين عملها (`sales.cashier_id`،
  `expenses.recorded_by`، `audit_logs.user_id`، و`created_by` في السلف والإجازات والبونص).
- **الحضور والشيفت**: `attendance` صف لكل موظف في اليوم، `work_sessions` الجلسة الفعلية وربطها بالشيفت،
  `shift_members` الموظفين على الشيفت، `shift_handovers` تسليم الدرج، و`cash_out_requests` مصروف من الدرج بموافقة.
- **الرواتب**: `salary_history` تاريخ المرتب، `employee_advances` + `advance_installments` السلف وأقساطها،
  `payroll_bonuses` البونص، `payroll_month_locks` قفل الشهر.
- **نقطة البيع**: `sales` الفاتورة و`sale_items` بنودها؛ كل بند بيشاور على الدوا والتشغيلة وبيخزّن نسخة من الاسم
  والسعر وقت البيع، فالفاتورة القديمة ما بتتأثرش بتغيير الدوا. `customers` العميل والولاء والدين، `drivers` التوصيل.
- **المخزون والمشتريات**: `medicines` الدوا (عام على الفروع)، `medicine_batches` التشغيلات والصلاحية والكميات،
  `stock_movements` كل حركة بمين وإمتى، `purchase_orders` + `purchase_order_items`، `supplier_payments`،
  `supplier_credit_notes`، و`stock_transfers` التحويل بين الفروع.
- **التدقيق**: `audit_logs` صف لكل حدث مهم (مين، إمتى، أي فرع، أي جلسة)، `notifications` التنبيهات،
  `sequence_counters` عدادات أرقام الفواتير وأوامر الشراء.
""")
    open(os.path.join(ROOT, "docs", "database-erd.md"), "w", encoding="utf-8").write("\n".join(md) + "\n")
    print("tables=%d fks=%d uniques=%d indexes=%d no_fk=%d"
          % (len(tables), len(fk_rows), len(uniq_rows), len(idx_rows), len(no_fk)))


if __name__ == "__main__":
    main()
