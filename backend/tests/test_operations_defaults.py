"""The operations settings screen shows a default when the key was never written. Those numbers must be the
ones the server actually falls back to, or the screen lies in a friendlier font.

The screen's copies live in frontend/src/modules/platform/pages/SettingsPage.tsx as
HELD_INVOICE_DEFAULT_HOURS and ATTENDANCE_GRACE_DEFAULT_MIN.
"""
from app.modules.hr.attendance_service import DEFAULT_GRACE_MIN
from app.modules.pos.held_service import DEFAULT_TTL_HOURS


def test_held_invoice_default_matches_the_screen():
    assert DEFAULT_TTL_HOURS == 24


def test_attendance_grace_default_matches_the_screen():
    assert DEFAULT_GRACE_MIN == 120
