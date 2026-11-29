"""Repository test-discovery guard; never a production Skill dependency."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

RUNNER = Path(__file__).resolve().parents[1] / 'tools' / 'run_skill_tests.py'


class TestRunnerTests(unittest.TestCase):
    def invoke(self, source=None, pattern='test_*.py'):
        with tempfile.TemporaryDirectory(prefix='skill-test-runner-') as directory:
            if source is not None:
                (Path(directory) / 'test_sample.py').write_text(source, encoding='utf-8')
            return subprocess.run([sys.executable, '-I', '-S', '-B', str(RUNNER), directory, '-p', pattern],
                                  capture_output=True, text=True, timeout=30)

    def test_same_module_names_in_multiple_directories_remain_local(self):
        with tempfile.TemporaryDirectory(prefix='skill-test-runner-') as directory:
            root = Path(directory)
            suites = [root / name for name in ('et suite', 'wps suite')]
            for i, suite in enumerate(suites):
                suite.mkdir()
                (suite / 'read_wps.py').write_text(f'TOKEN = {i}\n', encoding='utf-8')
                (suite / 'test_sample.py').write_text(
                    'import sys, unittest\nfrom read_wps import TOKEN\n'
                    'class Sample(unittest.TestCase):\n    def test_local_module(self):\n'
                    f'        self.assertEqual(TOKEN, {i})\n'
                    '        self.assertTrue(sys.flags.isolated and sys.flags.no_site)\n', encoding='utf-8',
                )
                (suite / 'test_skip.py').write_text('raise ImportError("excluded")\n', encoding='utf-8')
                (suite / 'unexpected.py').write_text('raise ImportError("pattern mismatch")\n', encoding='utf-8')
            result = subprocess.run([sys.executable, '-I', '-S', '-B', str(RUNNER),
                                     *(path.name for path in suites), '-p', '*.py', '--exclude', 'test_skip.py',
                                     '--exclude', 'unexpected.py'],
                                    cwd=root, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.count('Collected 1 tests'), 2)

    def test_multiple_directories_continue_after_failure_without_masking_status(self):
        with tempfile.TemporaryDirectory(prefix='skill-test-runner-') as directory:
            root = Path(directory)
            failed, passed = root / 'failed', root / 'passed'
            failed.mkdir()
            passed.mkdir()
            (failed / 'test_sample.py').write_text('raise ImportError("fixture unavailable")\n', encoding='utf-8')
            (passed / 'test_sample.py').write_text(
                'import unittest\nclass Sample(unittest.TestCase):\n    def test_ok(self):\n'
                '        self.assertTrue(True)\n', encoding='utf-8',
            )
            result = subprocess.run([sys.executable, '-I', '-S', '-B', str(RUNNER), str(failed), str(passed)],
                                    capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 1)
            self.assertIn('fixture unavailable', result.stderr)
            self.assertIn(f'Collected 1 tests from {passed}', result.stdout)
            self.assertEqual(result.stderr.count('Ran 1 test'), 2)

    def test_empty_discovery_is_not_success(self):
        result = self.invoke()
        self.assertEqual(result.returncode, 2)
        self.assertIn('Collected 0 tests', result.stdout)
        self.assertIn('failed verification', result.stderr)

    def test_real_tests_are_counted_and_run(self):
        result = self.invoke('import unittest\nclass Sample(unittest.TestCase):\n    def test_ok(self):\n        self.assertEqual(2 + 2, 4)\n')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Collected 1 tests', result.stdout)
        self.assertIn('Ran 1 test', result.stderr)

    def test_failures_keep_nonzero_exit_and_diagnostics(self):
        result = self.invoke('import unittest\nclass Sample(unittest.TestCase):\n    def test_bad(self):\n        self.fail("expected failure")\n')
        self.assertEqual(result.returncode, 1)
        self.assertIn('expected failure', result.stderr)

    def test_import_error_cannot_be_reported_as_a_passing_suite(self):
        result = self.invoke('raise ImportError("fixture unavailable")\n')
        self.assertEqual(result.returncode, 1)
        self.assertIn('fixture unavailable', result.stderr)

    def test_nonmatching_pattern_cannot_be_reported_as_a_passing_suite(self):
        result = self.invoke('import unittest\n', pattern='missing_*.py')
        self.assertEqual(result.returncode, 2)
        self.assertIn('Collected 0 tests', result.stderr + result.stdout)

    def test_exclude_filters_specified_test_file(self):
        with tempfile.TemporaryDirectory(prefix='skill-test-runner-') as directory:
            root = Path(directory)
            (root / 'test_keep.py').write_text(
                'import unittest\nclass Keep(unittest.TestCase):\n    def test_ok(self):\n        self.assertTrue(True)\n',
                encoding='utf-8',
            )
            (root / 'test_skip.py').write_text(
                'raise ImportError("excluded file must not be imported")\n',
                encoding='utf-8',
            )
            result = subprocess.run(
                [sys.executable, '-I', '-S', '-B', str(RUNNER), directory, '--exclude', 'test_skip.py'],
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('Collected 1 tests', result.stdout)


if __name__ == '__main__':
    unittest.main()
