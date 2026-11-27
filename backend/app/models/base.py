from datetime import datetime
from sqlalchemy import (
    Column,
    Integer,
    String,
    Float,
    Numeric,
    Boolean,
    Date,
    DateTime,
    Text,
    ForeignKey,
    CheckConstraint,
    Index,
    event,
    text,
)
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.orm import relationship
from app.core.database import Base
from app.core import clock
from app.core import db_constraints



# Money is stored as exact NUMERIC (no binary float drift in SQL SUM/compare). asdecimal=False keeps the
# Python side a float, so routers, schemas and the JSON API are unchanged. Totals use 2 decimals, per-unit
# prices and costs 4. Money maths still goes through the Decimal helpers in services.py.
Money = Numeric(14, 2, asdecimal=False)


Price = Numeric(14, 4, asdecimal=False)


def local_now() -> datetime:
    return clock.now()
