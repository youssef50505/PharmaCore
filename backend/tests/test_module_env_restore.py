"""A PHARMACORE_* flag a test module drops must be back for the module after it.

The `_module_env` fixture in `conftest.py` used to restore only the keys a module changed at import time. A module
that pops a flag at run time (the empty-database class pops `PHARMACORE_DEMO_DATA` in `setUpClass`) left every
module after it without the flag, and the damage surfaced in an unrelated file - "no accounts yet", a `None` user -
where nothing pointed at the module that caused it. Which files failed depended on the order pytest ran them in.

This test runs four throwaway modules in their own pytest process, in file order: drop the flag, check it is back,
invent a flag, check it did not outlive its module. Under the old fixture the second module fails.
"""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parent

THROWAWAY = {
    "test_01_drops_the_flag.py": (
        "import os\n"
        "\n"
        "def test_drops_the_flag():\n"
        "    os.environ.pop('PHARMACORE_DEMO_DATA', None)\n"
        "    assert 'PHARMACORE_DEMO_DATA' not in os.environ\n"
    ),
    "test_02_the_flag_is_back.py": (
        "import os\n"
        "\n"
        "def test_the_flag_is_back():\n"
        "    assert os.environ.get('PHARMACORE_DEMO_DATA') == '1', (\n"
        "        'the module before this one took PHARMACORE_DEMO_DATA away and nothing put it back')\n"
    ),
    "test_03_invents_a_flag.py": (
        "import os\n"
        "\n"
        "def test_invents_a_flag():\n"
        "    os.environ['PHARMACORE_INVENTED_BY_A_TEST'] = '1'\n"
        "    assert os.environ['PHARMACORE_INVENTED_BY_A_TEST'] == '1'\n"
    ),
    "test_04_the_flag_did_not_outlive_it.py": (
        "import os\n"
        "\n"
        "def test_the_flag_did_not_outlive_its_module():\n"
        "    assert 'PHARMACORE_INVENTED_BY_A_TEST' not in os.environ, (\n"
        "        'a flag a module invented at run time outlived it')\n"
    ),
}


class ModuleEnvRestore(unittest.TestCase):
    def test_a_flag_a_module_drops_is_back_for_the_module_after_it(self):
        with tempfile.TemporaryDirectory(prefix="env_restore_", dir=HERE) as d:
            for name, body in THROWAWAY.items():
                Path(d, name).write_text(body, encoding="utf-8")
            env = dict(os.environ)
            env["PHARMACORE_DEMO_DATA"] = "1"
            env.pop("PHARMACORE_INVENTED_BY_A_TEST", None)
            proc = subprocess.run(
                [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", d],
                cwd=str(BACKEND), capture_output=True, text=True, env=env, timeout=180,
            )
            self.assertEqual(proc.returncode, 0,
                             "the throwaway modules did not all pass:\n" + proc.stdout[-2500:] + proc.stderr[-1500:])


if __name__ == "__main__":
    unittest.main()
