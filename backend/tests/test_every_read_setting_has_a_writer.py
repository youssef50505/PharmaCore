"""Every setting the backend reads must have somewhere in the UI that writes it.

A key the server reads and nobody can set is invisible behaviour: the feature it controls is decided by a
fallback nobody can see or change. That is how the e-invoice tab, the payroll numbers, the backup numbers and
the two operations keys sat unset. This test is the ratchet against the whole family coming back.

The two sides are read from the code itself, not from a hand-written list:
  * read    - the setting keys the backend looks up (get_settings_dict(...).get("k"), _setting(settings, "k"),
              SystemSetting.key == "k", settings.get("k"), and the *_KEY = "k" constants)
  * written - the keys the settings screens hand to setField(...) or list in a field tuple

A key on the left and not on the right fails, and the message names it.
"""
import re
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "app"
FRONTEND = Path(__file__).resolve().parents[2] / "frontend" / "src"

READ_PATTERNS = [
    r'get_settings_dict\([^)]*\)\s*\.get\(\s*"([a-z0-9_]+)"',
    r'_setting\(\s*settings\s*,\s*"([a-z0-9_]+)"',
    r'SystemSetting\.key\s*==\s*"([a-z0-9_]+)"',
    r'\bsettings\.get\(\s*"([a-z0-9_]+)"',
    r'_KEY\s*=\s*"([a-z0-9_]+)"',
    r'KEY\s*=\s*"([a-z0-9_]+)"\s*#',
]

WRITE_PATTERNS = [
    r"setField\(\s*'([a-z0-9_]+)'",
    r'setField\(\s*"([a-z0-9_]+)"',
    r"\[\s*'([a-z0-9_]+)'\s*,\s*'",  # field tuples: ['payroll_hours_divisor', 'label', ...]
    r"key:\s*'([a-z0-9_]+)'",  # the shared-device card's { key: 'session_pin_required', ... } tuples
]


def _scan(root: Path, patterns):
    found = set()
    for path in root.rglob("*.py" if root.name == "app" else "*.tsx"):
        text = path.read_text(encoding="utf-8", errors="ignore")
        for pattern in patterns:
            found.update(re.findall(pattern, text))
    return found


def test_every_read_setting_has_a_writer():
    read = _scan(BACKEND, READ_PATTERNS)
    written = _scan(FRONTEND, WRITE_PATTERNS)
    missing = sorted(k for k in read - written if not k.startswith(("pharmacore_", "settings_")))
    assert not missing, (
        "these settings are read by the backend and nothing in the UI writes them: "
        + ", ".join(missing)
    )


def test_reports_whitelist_keys_no_screen_writes(capsys=None):
    """The other direction, as a warning and not a failure: a key the API accepts that no screen writes is a
    whitelist entry with no owner. It is printed rather than asserted because some keys are written by the
    setup wizard or by the seed, and a hard failure there would block a legitimate change."""
    from app.modules.platform.settings_rules import VALIDATORS

    written = _scan(FRONTEND, WRITE_PATTERNS)
    orphans = sorted(k for k in VALIDATORS if k not in written)
    if orphans:
        print("whitelist keys no screen writes: " + ", ".join(orphans))
