"""Repository maintenance runner: discover suites and reject empty discovery.

Run each Skill in a separate process to avoid same-named fixture module collisions.
This tool is not a production Skill dependency or part of an independent Skill ZIP.
"""
import argparse
from pathlib import Path
import subprocess
import sys
import unittest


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
    args = parser.parse_args(argv)
    if len(args.directories) > 1:
        return _run_separate(args.directories, args.pattern, args.exclude)
    directory = args.directories[0]
    if not directory.is_dir():
        print('Test directory does not exist: ' + str(directory), file=sys.stderr)
        return 2
    loader = _SelectiveLoader(args.exclude)
    try:
        suite = loader.discover(str(directory), pattern=args.pattern)
    except (ImportError, OSError) as exc:
        print('Test discovery failed: ' + str(exc), file=sys.stderr)
        return 2
    count = suite.countTestCases()
    print(f'Collected {count} tests from {directory} ({args.pattern})', flush=True)
    if not count:
        print('No tests collected; this is a failed verification.', file=sys.stderr)
        return 2
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() and not loader.errors else 1


if __name__ == '__main__':
    sys.exit(main())
