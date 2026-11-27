import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.modules.platform.pg_restore_errors import restore_failure  # noqa: E402

SET_ERR = ('pg_restore: error: could not execute query: ERROR:  unrecognized configuration parameter "transaction_timeout"\n'
           "Command was: SET transaction_timeout = 0;\n")
REAL_ERR = ('pg_restore: error: could not execute query: ERROR:  relation "users" does not exist\n'
            "Command was: COPY public.users (id) FROM stdin;\n")
WARN = "pg_restore: warning: errors ignored on restore: {}\n"


class RestoreFailureTests(unittest.TestCase):
    def test_clean_exit_is_fine(self):
        self.assertIsNone(restore_failure(0, ""))

    def test_only_the_known_harmless_statement_is_fine(self):
        self.assertIsNone(restore_failure(1, SET_ERR + WARN.format(1)))

    def test_real_error_fails_and_is_named(self):
        msg = restore_failure(1, SET_ERR + REAL_ERR + WARN.format(2))
        self.assertIn("COPY public.users", msg)

    def test_warning_only_failure_fails(self):
        self.assertIsNotNone(restore_failure(1, WARN.format(1)))


if __name__ == "__main__":
    unittest.main()
