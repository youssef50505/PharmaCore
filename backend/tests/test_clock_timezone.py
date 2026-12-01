"""The backend clock runs on Africa/Cairo wall time whatever the server timezone is."""
import importlib
import os
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from app.core import clock

REAL_CLOCK = True  # conftest: do not freeze the business clock for the clock's own contract tests


def _cairo_now():
    return datetime.now(ZoneInfo("Africa/Cairo")).replace(tzinfo=None)


def test_now_is_cairo_wall_time():
    assert abs(clock.now() - _cairo_now()) < timedelta(seconds=2)


def test_today_matches_now_date():
    assert clock.today() == clock.now().date()


def test_independent_of_server_timezone():
    if not hasattr(time, "tzset"):
        pytest.skip("time.tzset is POSIX-only")
    old = os.environ.get("TZ")
    try:
        for tz in ("UTC", "America/Los_Angeles", "Pacific/Auckland"):
            os.environ["TZ"] = tz
            time.tzset()
            assert abs(clock.now() - _cairo_now()) < timedelta(seconds=2), tz
    finally:
        if old is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = old
        time.tzset()


def test_day_boundary_late_evening_utc_is_next_day_in_cairo():
    # 22:30 UTC on a winter day is 00:30 the next day in Cairo (UTC+2).
    v = datetime(2026, 11, 26, 22, 30, tzinfo=timezone.utc)
    assert clock.to_local_naive(v) == datetime(2026, 11, 27, 0, 30)


def test_naive_input_is_left_alone():
    v = datetime(2026, 11, 27, 9, 0)
    assert clock.to_local_naive(v) is v


def test_env_override_and_invalid_name(monkeypatch):
    monkeypatch.setenv("PHARMACORE_TZ", "Europe/London")
    try:
        mod = importlib.reload(clock)
        assert str(mod.APP_TZ) == "Europe/London"
        monkeypatch.setenv("PHARMACORE_TZ", "Not/AZone")
        with pytest.raises(RuntimeError):
            importlib.reload(clock)
    finally:
        monkeypatch.delenv("PHARMACORE_TZ", raising=False)
        importlib.reload(clock)
