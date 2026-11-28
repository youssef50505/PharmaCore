"""One rule for every ?month= parameter: the month must exist and the year must be one the reports can compute.
Without it, month=0000-05 or 9999-12 reached date arithmetic and answered 500."""
from app.core.errors import ApiError

MIN_YEAR, MAX_YEAR = 2000, 2100


def check_year_month(y: int, m: int) -> None:
    if not 1 <= m <= 12 or not MIN_YEAR <= y <= MAX_YEAR:
        raise ApiError(400, "month_invalid", "Invalid month.")
