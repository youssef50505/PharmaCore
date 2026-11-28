"""Request bodies for customers and drivers."""
from typing import Optional

from pydantic import BaseModel


class DriverIn(BaseModel):
    name: Optional[str] = None
    phone: Optional[str] = None
    is_active: Optional[bool] = None
