"""Request bodies for reports."""
from datetime import datetime
from typing import Optional
from app.models import Sale


class _Scope:
    """The sales an analytics report covers: completed sales, optionally of one branch and one date window."""

    def __init__(self, branch_id: Optional[int], start: Optional[datetime], end: Optional[datetime]):
        self.branch_id = branch_id
        self.start = start
        self.end = end

    def apply(self, q):
        """Narrow a query that already joins or selects from Sale."""
        q = q.filter(Sale.status == "completed")
        if self.start is not None:
            q = q.filter(Sale.created_at >= self.start, Sale.created_at < self.end)
        if self.branch_id:
            q = q.filter(Sale.branch_id == self.branch_id)
        return q
