"""The parallel runner must report failures without dropping other modules."""
import contextlib
import io
from pathlib import Path
import re
import tempfile
import unittest
from unittest import mock

from scripts import run_tests


class RunnerTest(unittest.TestCase):
    def test_discovery_runs_both_suites_and_propagates_failures(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for folder in ("hook", "tests"):
                (root / folder).mkdir()
                (root / folder / "__init__.py").touch()
            (root / "hook" / "test_pass.py").write_text(
                "import unittest\nclass Test(unittest.TestCase):\n"
                "    def test_pass(self): self.assertTrue(True)\n", encoding="utf-8")
            broken = root / "tests" / "test_fail.py"
            for source in (
                "import unittest\nclass Test(unittest.TestCase):\n"
                "    def test_fail(self): self.fail('failure sentinel')\n",
                "raise RuntimeError('import sentinel')\n",
                "import unittest\nclass Test(unittest.TestCase):\n"
                "    def test_pass(self): self.assertTrue(True)\n",
            ):
                with self.subTest(source=source):
                    broken.write_text(source, encoding="utf-8")
                    output = io.StringIO()
                    with mock.patch.object(run_tests, "ROOT", root), \
                            contextlib.redirect_stdout(output):
                        code = run_tests.main(["--jobs", "2"])
                    self.assertEqual(code, int("sentinel" in source))
                    self.assertIn("test_pass.py:", output.getvalue())
                    self.assertIn("test_fail.py:", output.getvalue())
                    self.assertIn("2 test processes in", output.getvalue())

    def test_the_parts_of_a_sliced_module_run_every_test_once_and_keep_its_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tests").mkdir()
            (root / "tests" / "__init__.py").touch()
            (root / "tests" / "test_big.py").write_text(
                "import unittest\nclass Test(unittest.TestCase):\n"
                + "".join(f"    def test_{n}(self): self.assertNotEqual({n}, 4)\n" for n in range(7)),
                encoding="utf-8")
            output, codes = io.StringIO(), []
            with mock.patch.object(run_tests, "ROOT", root), \
                    mock.patch.object(run_tests, "SLICE_BYTES", 100), \
                    contextlib.redirect_stdout(output):
                for part in ("1/3", "2/3", "3/3"):
                    codes.append(run_tests.main(["--jobs", "2", "--part", part]))
        ran = re.findall(r"^test_(\d) .*\.\.\. (ok|FAIL)$", output.getvalue(), re.M)
        self.assertEqual(sorted(ran), [(str(n), "FAIL" if n == 4 else "ok") for n in range(7)])
        self.assertEqual(sorted(codes), [0, 0, 1])

    def test_launch_error_fails_without_abandoning_other_modules(self):
        with mock.patch.object(run_tests, "run_slice", side_effect=OSError("launch failed")) as run, \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(run_tests.main(["--jobs", "2"]), 1)
        self.assertGreater(run.call_count, 1)

    def test_invalid_worker_count_and_empty_discovery_fail(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(run_tests, "ROOT", Path(tmp)), \
                contextlib.redirect_stderr(io.StringIO()):
            for args in (["--jobs", "0"], ["--jobs", "-1"], ["--part", "0/3"], ["--part", "4/3"], ["--part", "x"], []):
                with self.subTest(args=args), self.assertRaises(SystemExit) as error:
                    run_tests.main(args)
                self.assertEqual(error.exception.code, 2)
