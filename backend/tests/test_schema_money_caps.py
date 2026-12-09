"""Money fields reject finite-but-huge values (they would overflow NUMERIC on PostgreSQL and answer 500)."""
import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from pydantic import ValidationError  # noqa: E402
from app import schemas  # noqa: E402

BIG = schemas.MAX_MONEY + 1
FIELDS = [
    (name, field) for name, cls in vars(schemas).items()
    if isinstance(cls, type) and issubclass(cls, schemas.BaseModel) and cls.__module__.startswith(schemas.__name__)
    for field, info in cls.model_fields.items()
    if any(k in field for k in ("price", "cost", "amount", "debt_balance"))
    for name in [cls.__name__]
    if any(t in str(info.annotation) for t in ("float", "Decimal"))
]


class MoneyCapTests(unittest.TestCase):
    def test_every_float_money_field_has_an_upper_bound(self):
        self.assertTrue(FIELDS)
        missing = []
        for cls_name, field in FIELDS:
            cls = getattr(schemas, cls_name)
            info = cls.model_fields[field]
            if not any(getattr(m, "le", None) for m in info.metadata):
                missing.append(f"{cls_name}.{field}")
        self.assertEqual(missing, [])


if __name__ == "__main__":
    unittest.main()
