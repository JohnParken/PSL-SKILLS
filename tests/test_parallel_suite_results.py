"""Exercise the aggregate runner with independent subprocess fixture suites."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


def _write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _make_fixture(root, *, machine_runner=True):
    """Copy the runners and build small suites without touching repository data."""
    tools = root / "tools"
    tools.mkdir(parents=True)
    if machine_runner:
        shutil.copy2(ROOT / "tools/run_all_tests.py", tools / "run_all_tests.py")
        shutil.copy2(ROOT / "tools/run_skill_tests.py", tools / "run_skill_tests.py")
    else:
        shutil.copy2(ROOT / "tools/run_all_tests.py", tools / "run_all_tests.py")
        _write(tools / "run_skill_tests.py", "print('Collected 1 tests from fixture')\n")

    suites = {
        "alpha": (
            "import unittest\n"
            "class OnlySkipped(unittest.TestCase):\n"
            "    @unittest.skip('method skip fixture')\n"
            "    def test_skip(self):\n"
            "        self.fail('must remain skipped')\n"
        ),
        "beta": (
            "import unittest\n"
            "class ClassSkipped(unittest.TestCase):\n"
            "    @classmethod\n"
            "    def setUpClass(cls):\n"
            "        raise unittest.SkipTest('class skip fixture')\n"
            "    def test_skip(self):\n"
            "        self.fail('class setup prevents this test')\n"
        ),
        "delta": (
            "import unittest\n"
            "class Failure(unittest.TestCase):\n"
            "    def test_failure(self):\n"
            "        self.fail('expected fixture failure')\n"
        ),
        "gamma": (
            "import unittest\n"
            "class Partial(unittest.TestCase):\n"
            "    @unittest.skip('partial skip fixture')\n"
            "    def test_skip(self):\n"
            "        self.fail('must remain skipped')\n"
            "    def test_run(self):\n"
            "        self.assertTrue(True)\n"
            "    def test_subtest_skip_keeps_parent_counted(self):\n"
            "        with self.subTest(value=1):\n"
            "            self.skipTest('subtest skip fixture')\n"
            "        self.assertTrue(True)\n"
        ),
    }
    for name, source in suites.items():
        _write(root / "skills" / name / "scripts/test/test_fixture.py", source)

    passing_test = (
        "import unittest\n"
        "class Passing(unittest.TestCase):\n"
        "    def test_run(self):\n"
        "        self.assertTrue(True)\n"
    )
    _write(root / "tools/artifact_lifecycle/scripts/test/test_fixture.py", passing_test)
    _write(root / "tests/test_fixture.py", passing_test)
    _write(root / "tests/pptx/test_fixture.py", passing_test)


class ParallelSuiteResultTests(unittest.TestCase):
    def _run_aggregate(self, root, jobs):
        environment = os.environ.copy()
        environment["TLL_XLSX_TEST_PYTHON"] = str(root / "missing-python")
        result = subprocess.run(
            [sys.executable, "-I", "-S", "-B", str(root / "tools/run_all_tests.py"), "--jobs", str(jobs)],
            cwd=root,
            env=environment,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertTrue(result.stdout.splitlines(), result.stderr)
        return result, json.loads(result.stdout.splitlines()[-1])

    def test_skip_and_failure_results_stay_correct_in_serial_and_parallel_runs(self):
        with tempfile.TemporaryDirectory(prefix="parallel-suite-results-") as directory:
            root = Path(directory)
            _make_fixture(root)
            reports = []
            for jobs in (1, 4):
                with self.subTest(jobs=jobs):
                    result, report = self._run_aggregate(root, jobs)
                    self.assertEqual(result.returncode, 1, result.stderr)
                    suites = {item["suite"].split("/")[1]: item for item in report["suites"]
                              if item["suite"].startswith("skills/")}
                    self.assertEqual(suites["alpha"]["status"], "failed")
                    self.assertEqual(suites["alpha"]["tests_executed"], 0)
                    self.assertEqual(suites["alpha"]["reason"], "no test cases executed")
                    self.assertEqual(suites["alpha"]["raw_exit_code"], 0)
                    self.assertEqual(suites["alpha"]["tests"], 1)
                    self.assertEqual(suites["alpha"]["tests_run"], 1)
                    self.assertEqual(suites["beta"]["status"], "failed")
                    self.assertEqual(suites["beta"]["tests_executed"], 0)
                    self.assertEqual(suites["beta"]["tests_run"], 0)
                    self.assertEqual(suites["gamma"]["status"], "passed")
                    self.assertEqual(suites["gamma"]["tests"], 3)
                    self.assertEqual(suites["gamma"]["tests_run"], 3)
                    self.assertEqual(suites["gamma"]["tests_executed"], 2)
                    self.assertEqual(suites["gamma"]["skipped"], 2)
                    self.assertEqual(suites["delta"]["status"], "failed")
                    self.assertEqual(suites["delta"]["exit_code"], 1)
                    self.assertNotIn("raw_exit_code", suites["delta"])
                    self.assertEqual(report["tests"], 9)
                    self.assertEqual(report["tests_run"], 8)
                    self.assertEqual(report["tests_executed"], 6)
                    self.assertEqual(report["skipped"], 4)
                    self.assertFalse(report["ok"])
                    reports.append([
                        {key: item.get(key) for key in (
                            "suite", "status", "exit_code", "tests", "tests_run", "tests_executed",
                            "skipped", "reason", "raw_exit_code",
                        )}
                        for item in report["suites"]
                    ])
            self.assertEqual(reports[0], reports[1])

    def test_successful_child_without_machine_result_fails_closed(self):
        with tempfile.TemporaryDirectory(prefix="parallel-suite-missing-result-") as directory:
            root = Path(directory)
            _make_fixture(root, machine_runner=False)
            result, report = self._run_aggregate(root, 1)
            self.assertEqual(result.returncode, 1, result.stderr)
            suite = next(item for item in report["suites"] if item["suite"] == "skills/alpha/scripts/test")
            self.assertEqual(suite["status"], "failed")
            self.assertEqual(suite["exit_code"], 1)
            self.assertEqual(suite["raw_exit_code"], 0)
            self.assertEqual(suite["tests"], 1)
            self.assertEqual(suite["reason"], "test runner succeeded without a valid machine result")


if __name__ == "__main__":
    unittest.main()
