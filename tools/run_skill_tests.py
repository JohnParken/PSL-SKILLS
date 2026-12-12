"""Repository maintenance runner: discover suites and reject empty discovery.

Run each Skill in a separate process to avoid same-named fixture module collisions.
This tool is not a production Skill dependency or part of an independent Skill ZIP.
"""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import unittest

_RESULT_PREFIX = 'PSL_SKILL_TEST_RESULT='


class _ExecutionCountingResult(unittest.TextTestResult):
    """Count real test cases that ran, excluding individual test-case skips."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.started_test_cases = 0
        self.individual_skips = 0
        self.active_test_case = None

    def startTest(self, test):
        super().startTest(test)
        if isinstance(test, unittest.TestCase):
            self.started_test_cases += 1
            self.active_test_case = test

    def stopTest(self, test):
        if test is self.active_test_case:
            self.active_test_case = None
        super().stopTest(test)

    def addSkip(self, test, reason):
        if test is self.active_test_case:
            self.individual_skips += 1
        super().addSkip(test, reason)

    @property
    def tests_executed(self):
        return self.started_test_cases - self.individual_skips


class _SelectiveLoader(unittest.TestLoader):
    """Apply filename exclusions before importing test modules during discovery."""

    def __init__(self, excluded):
        super().__init__()
        self.excluded = frozenset(excluded)

    def _match_path(self, path, full_path, pattern):
        return path not in self.excluded and super()._match_path(path, full_path, pattern)


def _run_separate(directories, pattern, excluded):
    """Invoke single-directory discovery in a fresh interpreter for every suite."""
    commands = [sys.executable, '-I', '-B']
    if sys.flags.no_site:
        commands.append('-S')
    commands.extend((str(Path(__file__).resolve()), f'--pattern={pattern}'))
    commands.extend(f'--exclude={item}' for item in excluded)
    status = 0
    for directory in directories:
        try:
            code = subprocess.run([*commands, str(directory.absolute())], check=False).returncode
        except OSError as exc:
            print(f'Cannot start test suite {directory}: {exc}', file=sys.stderr)
            code = 2
        if code not in (0, 1, 2):
            print(f'Test process exited unexpectedly for {directory}: {code}', file=sys.stderr)
            code = 1
        status = max(status, code)
    return status


def main(argv=None):
    """Discover tests in requested directories and return the unittest result status."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directories', type=Path, nargs='+', help='Test directories; multiple suites run in separate Python processes.')
    parser.add_argument('-p', '--pattern', default='test_*.py')
    parser.add_argument('--exclude', action='append', default=[], help='Test filenames to exclude from discovery.')
    parser.add_argument('--machine-result', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.machine_result and len(args.directories) > 1:
        parser.error('--machine-result requires exactly one test directory')
    if len(args.directories) > 1:
        return _run_separate(args.directories, args.pattern, args.exclude)
    directory = args.directories[0]
    if not directory.is_dir():
        print('Test directory does not exist: ' + str(directory), file=sys.stderr)
        if args.machine_result:
            print(_RESULT_PREFIX + '{"tests":0,"tests_run":0,"tests_executed":0,"skipped":0}', flush=True)
        return 2
    loader = _SelectiveLoader(args.exclude)
    try:
        suite = loader.discover(str(directory), pattern=args.pattern)
    except (ImportError, OSError) as exc:
        print('Test discovery failed: ' + str(exc), file=sys.stderr)
        if args.machine_result:
            print(_RESULT_PREFIX + '{"tests":0,"tests_run":0,"tests_executed":0,"skipped":0}', flush=True)
        return 2
    count = suite.countTestCases()
    print(f'Collected {count} tests from {directory} ({args.pattern})', flush=True)
    if not count:
        print('No tests collected; this is a failed verification.', file=sys.stderr)
        if args.machine_result:
            print(_RESULT_PREFIX + '{"tests":0,"tests_run":0,"tests_executed":0,"skipped":0}', flush=True)
        return 2
    result = unittest.TextTestRunner(verbosity=2, resultclass=_ExecutionCountingResult).run(suite)
    if args.machine_result:
        machine_result = {
            'tests': count,
            'tests_run': result.testsRun,
            'tests_executed': result.tests_executed,
            'skipped': len(result.skipped),
        }
        print(_RESULT_PREFIX + json.dumps(machine_result, separators=(',', ':')), flush=True)
    return 0 if result.wasSuccessful() and not loader.errors else 1


if __name__ == '__main__':
    sys.exit(main())
