"""Exercise CI comparison selection against isolated Git objects and refs."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

TOOL = Path(__file__).resolve().parents[1] / 'tools/ci_diff_base.py'


class CiDiffBaseTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.git('init', '-q')
        self.tree = self.git('hash-object', '-t', 'tree', '--stdin', input_data=b'')
        self.base = self.make_object('Default root')
        self.tip = self.make_object('Feature', self.base)
        self.updated_base = self.make_object('Default advance', self.base)
        self.git('update-ref', 'refs/remotes/origin/main', self.updated_base)
        self.git('update-ref', 'HEAD', self.tip)

    def git(self, *args, input_data=None):
        return subprocess.run(['git', *args], cwd=self.root, input=input_data,
                              capture_output=True, check=True).stdout.decode('ascii').strip()

    def make_object(self, message, *parents):
        lines = [f'tree {self.tree}', *(f'parent {parent}' for parent in parents),
                 'author CI Fixture <ci@example.invalid> 1700000000 +0000',
                 'committer CI Fixture <ci@example.invalid> 1700000000 +0000', '', message, '']
        return self.git('hash-object', '-w', '-t', 'commit', '--stdin', input_data='\n'.join(lines).encode('ascii'))

    def baseline(self, before, *, event='push', ref='refs/heads/feature'):
        result = subprocess.run([sys.executable, '-I', '-S', '-B', str(TOOL)], cwd=self.root, capture_output=True, text=True,
                                env=dict(os.environ, CI_EVENT=event, CI_BEFORE=before, CI_REF=ref, CI_DEFAULT_BRANCH='main'),
                                check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip().split(), result.stderr

    def test_regular_and_created_branch_use_the_expected_baselines(self):
        self.assertEqual(self.baseline(self.base)[0], ['diff', self.base])
        self.assertEqual(self.baseline(self.updated_base)[0], ['diff', self.updated_base])
        self.assertEqual(self.baseline('0' * 40)[0], ['diff', self.base])
        self.git('update-ref', 'HEAD', self.base)
        self.assertEqual(self.baseline('0' * 40, ref='refs/heads/main')[0], ['diff', self.tree])
        self.git('update-ref', 'HEAD', self.tip)
        self.assertEqual(self.baseline('0' * 40, ref='refs/heads/main')[0], ['diff', self.tree])

    def test_first_push_empty_tree_supports_diff_check_without_writing_objects(self):
        objects = self.root / '.git/objects'
        before = set(objects.rglob('*'))

        selection, _ = self.baseline('0' * 40, ref='refs/heads/main')

        self.assertEqual(selection, ['diff', self.tree])
        self.assertEqual(self.git('diff', '--check', selection[1], 'HEAD'), '')
        self.assertEqual(set(objects.rglob('*')), before)

    def test_merge_checkout_uses_its_own_first_parent(self):
        merged = self.make_object('GitHub merge', self.updated_base, self.tip)
        self.git('update-ref', 'HEAD', merged)
        self.assertEqual(self.baseline(self.base, event='pull_request', ref='refs/pull/42/merge')[0], ['diff', self.updated_base])

    def test_missing_before_requests_full_lint_and_truthful_whitespace_status(self):
        unknown = '2' * 40
        self.assertEqual(self.baseline(unknown)[0], ['all', self.base])
        selection, stderr = self.baseline(unknown, ref='refs/heads/main')
        self.assertEqual(selection, ['all', '-'])
        self.assertIn('no verifiable whitespace baseline', stderr)

    def test_shallow_boundary_is_not_a_first_commit(self):
        (self.root / '.git/shallow').write_text(self.tip + '\n', encoding='ascii')
        self.assertEqual(self.baseline('0' * 40)[0], ['all', '-'])
