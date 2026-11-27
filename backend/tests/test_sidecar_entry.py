"""Tests for the PyInstaller sidecar entrypoint, packaging spec, frozen paths, and clean Alembic migration chain."""
import ast
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

BACKEND_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_ROOT))

import sidecar_entry  # noqa: E402


class SidecarEntryTests(unittest.TestCase):
    def test_health_check_cli_returns_ok_and_all_routes(self):
        with tempfile.TemporaryDirectory(prefix="pharmacore_hc_") as tmp:
            env = dict(os.environ)
            env["DATABASE_URL"] = f"sqlite:///{(Path(tmp) / 'hc.db').as_posix()}"
            env["PHARMACORE_DATA_DIR"] = str(Path(tmp) / "data")
            env["PHARMACORE_BACKUP_DIR"] = str(Path(tmp) / "backups")
            proc = subprocess.run(
                [sys.executable, str(BACKEND_ROOT / "sidecar_entry.py"), "--health-check"],
                capture_output=True,
                text=True,
                env=env,
                timeout=60,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            payload = json.loads(proc.stdout.strip().splitlines()[-1])
            self.assertTrue(payload["ok"])
            self.assertGreaterEqual(payload["routes"], 140)

    def test_argument_parsing_defaults_and_flags(self):
        default_args = sidecar_entry.parse_args([])
        self.assertEqual(default_args.host, "127.0.0.1")
        self.assertEqual(default_args.port, 18420)
        self.assertEqual(default_args.log_level, "info")
        self.assertFalse(default_args.health_check)
        self.assertFalse(default_args.safe_upgrade)
        self.assertFalse(default_args.check)

        server_args = sidecar_entry.parse_args(["--host", "0.0.0.0", "--port", "19001", "--log-level", "warning"])
        self.assertEqual(server_args.host, "0.0.0.0")
        self.assertEqual(server_args.port, 19001)
        self.assertEqual(server_args.log_level, "warning")

        upgrade_args = sidecar_entry.parse_args(["--safe-upgrade", "--check"])
        self.assertTrue(upgrade_args.safe_upgrade)
        self.assertTrue(upgrade_args.check)
        self.assertFalse(upgrade_args.health_check)

        hc_args = sidecar_entry.parse_args(["--health-check"])
        self.assertTrue(hc_args.health_check)
        self.assertFalse(hc_args.safe_upgrade)

    def test_safe_upgrade_check_cli_runs_cleanly(self):
        with tempfile.TemporaryDirectory(prefix="pharmacore_sc_up_") as tmp:
            env = dict(os.environ)
            env["DATABASE_URL"] = f"sqlite:///{(Path(tmp) / 'up.db').as_posix()}"
            env["PHARMACORE_DATA_DIR"] = str(Path(tmp) / "data")
            env["PHARMACORE_BACKUP_DIR"] = str(Path(tmp) / "backups")
            proc = subprocess.run(
                [sys.executable, str(BACKEND_ROOT / "sidecar_entry.py"), "--safe-upgrade", "--check"],
                capture_output=True,
                text=True,
                env=env,
                timeout=60,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            self.assertIn("database:", proc.stdout)

    def test_frozen_meipass_resource_resolution(self):
        from app.core import database as dbm
        from app.modules.platform import safe_upgrade, system_status
        from app.shared import services

        fake_bundle = Path(tempfile.gettempdir()) / "pharmacore_fake_meipass"
        with mock.patch.object(sys, "frozen", True, create=True), \
             mock.patch.object(sys, "_MEIPASS", str(fake_bundle), create=True):
            self.assertEqual(sidecar_entry.resolve_bundle_root(), fake_bundle)
            self.assertEqual(safe_upgrade._resolve_root(), fake_bundle)
            self.assertEqual(system_status._migrations_root(), fake_bundle)
            self.assertEqual(services._resolve_font_dir(), fake_bundle / "app" / "shared" / "fonts")
            self.assertEqual(dbm._resolve_base_dir(), Path(sys.executable).resolve().parent)

    def test_pyinstaller_spec_valid_ast_and_required_bundles(self):
        spec_path = BACKEND_ROOT / "pharmacore_engine.spec"
        self.assertTrue(spec_path.is_file(), "backend/pharmacore_engine.spec must exist")
        source = spec_path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(spec_path))
        self.assertIsInstance(tree, ast.Module)

        # Verify datas tuples bundle migrations, alembic.ini, and app/shared/fonts
        tuple_pairs = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Tuple) and len(node.elts) == 2:
                if all(isinstance(e, ast.Constant) and isinstance(e.value, str) for e in node.elts):
                    tuple_pairs.add((node.elts[0].value, node.elts[1].value))

        self.assertIn(("migrations", "migrations"), tuple_pairs)
        self.assertIn(("alembic.ini", "."), tuple_pairs)
        self.assertIn(("app/shared/fonts", "app/shared/fonts"), tuple_pairs)
        self.assertIn('collect_submodules("app")', source)
        self.assertIn('"pharmacore-engine"', source)
        self.assertIn("exclude_binaries=True", source)
        self.assertIn("COLLECT(", source)

        req_build = BACKEND_ROOT / "requirements-build.txt"
        self.assertTrue(req_build.is_file())
        req_text = req_build.read_text(encoding="utf-8")
        self.assertIn("-r requirements.txt", req_text)
        self.assertIn("pyinstaller==6.13.0", req_text)

    def test_clean_alembic_full_migration_chain_baseline_to_head(self):
        from alembic import command
        from alembic.config import Config
        from sqlalchemy import create_engine, inspect, text

        with tempfile.TemporaryDirectory(prefix="pharmacore_alembic_chain_") as tmp:
            db_file = Path(tmp) / "fresh.db"
            eng = create_engine(
                f"sqlite:///{db_file.as_posix()}",
                connect_args={"check_same_thread": False},
                future=True,
            )
            try:
                cfg = Config(str(BACKEND_ROOT / "alembic.ini"))
                cfg.set_main_option("script_location", str(BACKEND_ROOT / "migrations"))
                with eng.connect() as conn:
                    conn.exec_driver_sql("PRAGMA foreign_keys=OFF")
                    cfg.attributes["connection"] = conn
                    command.upgrade(cfg, "head")
                    conn.commit()
                    conn.exec_driver_sql("PRAGMA foreign_keys=ON")

                insp = inspect(eng)
                tables = set(insp.get_table_names())
                for expected_table in (
                    "alembic_version",
                    "users",
                    "branches",
                    "medicines",
                    "medicine_batches",
                    "sales",
                    "sale_items",
                    "shifts",
                    "payroll_month_locks",
                    "revoked_tokens",
                    "shortage_requests",
                ):
                    self.assertIn(expected_table, tables, f"missing table {expected_table}")

                sales_indexes = {idx["name"] for idx in insp.get_indexes("sales")}
                self.assertIn("ix_sales_branch_status_created", sales_indexes)
                self.assertIn("ix_sales_eta_uuid", sales_indexes)

                batch_indexes = {idx["name"] for idx in insp.get_indexes("medicine_batches")}
                self.assertIn("ix_batches_branch_status_expiry", batch_indexes)

                med_cols = {c["name"] for c in insp.get_columns("medicines")}
                self.assertIn("egs_tax_code", med_cols)

                sale_cols = {c["name"] for c in insp.get_columns("sales")}
                self.assertIn("eta_uuid", sale_cols)
                self.assertIn("eta_status", sale_cols)

                with eng.connect() as conn:
                    version = conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
                from alembic.config import Config
                from alembic.script import ScriptDirectory

                head = ScriptDirectory.from_config(
                    Config(str(BACKEND_ROOT / "alembic.ini"))
                ).get_current_head()
                self.assertEqual(version, head)
            finally:
                eng.dispose()


if __name__ == "__main__":
    unittest.main()


def test_resolve_workers_cli_env_and_floor():
    import sidecar_entry as se

    assert se.resolve_workers(None, {}) == 1
    assert se.resolve_workers(None, {"WEB_CONCURRENCY": "4"}) == 4
    assert se.resolve_workers(None, {"WEB_CONCURRENCY": "abc"}) == 1
    assert se.resolve_workers(3, {"WEB_CONCURRENCY": "4"}) == 3
    assert se.resolve_workers(0, {}) == 1


def test_run_server_multi_worker_uses_import_string(monkeypatch):
    import sys
    import types

    import sidecar_entry as se

    calls = []
    fake = types.SimpleNamespace(run=lambda *a, **k: calls.append((a, k)))
    monkeypatch.setitem(sys.modules, "uvicorn", fake)
    assert se.run_server("0.0.0.0", 8000, "info", workers=4) == 0
    assert calls[0][0] == ("app.main:app",)
    assert calls[0][1]["workers"] == 4
