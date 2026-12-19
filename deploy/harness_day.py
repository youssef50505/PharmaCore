"""The app's calendar, for the harness scripts in this directory.

`deploy/write_day.py` and `deploy/production_walk.py` run on a CI runner whose clock is UTC and talk to an app that
stamps every sale and draws every day boundary in the pharmacy's timezone (`backend/app/core/clock.py`, default
Africa/Cairo). A date the script computes for itself is therefore wrong for two hours every night - between 00:00 and
02:00 Cairo the runner is still on yesterday - and again on the first night of every month. A harness that asks the
app about "today" while holding its own idea of today fails on a stack that is perfectly healthy (#1648).

So a harness never computes a day. It takes the day from a record the app itself just created (`day_of`), or asks the
app for its own today (`app_day`). Both return a `YYYY-MM-DD` string, which is what the query parameters take.
"""


def day_of(record, field="created_at"):
    """The app's date from a record the app created, e.g. a sale's `created_at`. None when the record does not say.

    `created_at` is stored as wall-clock time in the pharmacy's timezone (naive), so its first ten characters are the
    day the app put the record on - the same day the closing groups it under, whatever the harness's clock says.
    """
    if not isinstance(record, dict):
        return None
    value = str(record.get(field) or "")
    return value[:10] if len(value) >= 10 else None


def app_day(fetch, path="/api/finance/daily-closing"):
    """The app's own today, read from the closing page: asked without a day it answers for its today and says which
    day it used. `fetch(path)` returns the decoded closing page (a dict)."""
    sheet = fetch(path)
    day = sheet.get("day") if isinstance(sheet, dict) else None
    if not day:
        raise RuntimeError(f"the closing page did not say which day it answered for: {sheet!r}")
    return str(day)[:10]
