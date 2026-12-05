"""A PostgreSQL restore that fails half way tells the owner where the pre-restore copy is; the restore answer
says when the restored database is behind the code."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_restorenote_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rn.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.errors import ApiError  # noqa: E402
from app.modules.platform import restore_service as restore  # noqa: E402  (the restore work lives here)


class RestoreFailureNoteTests(unittest.TestCase):
    def test_failed_pg_restore_names_the_safety_copy(self):
        src = TMP / "src.dump"
        src.write_bytes(b"x")
        db = mock.Mock()
        with mock.patch.object(restore, "BACKUP_DIR", TMP), \
                mock.patch.object(restore, "pg_tools_available", return_value=True), \
                mock.patch.object(restore, "pg_dump_to", side_effect=lambda p: Path(p).write_bytes(b"safe")), \
                mock.patch.object(restore, "engine"), \
                mock.patch.object(restore, "pg_restore_from", side_effect=RuntimeError("pg_restore failed: boom")):
            with self.assertRaises(ApiError) as ctx:
                restore._restore_postgres(db, src, None)
        self.assertEqual(ctx.exception.code, "backup_failed")
        self.assertIn("pre_restore_safety_", ctx.exception.detail)

    def test_failed_safety_copy_says_nothing_changed(self):
        src = TMP / "src2.dump"
        src.write_bytes(b"x")
        with mock.patch.object(restore, "BACKUP_DIR", TMP), \
                mock.patch.object(restore, "pg_tools_available", return_value=True), \
                mock.patch.object(restore, "pg_dump_to", side_effect=RuntimeError("pg_dump failed: no space")), \
                mock.patch.object(restore, "engine"):
            with self.assertRaises(ApiError) as ctx:
                restore._restore_postgres(mock.Mock(), src, None)
        self.assertIn("Nothing was changed", ctx.exception.detail)

    def test_schema_behind_is_false_on_a_current_database(self):
        from app.core.database import Base, engine
        Base.metadata.create_all(bind=engine)
        self.assertFalse(restore._schema_behind())


if __name__ == "__main__":
    unittest.main()
