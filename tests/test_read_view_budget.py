"""Canonical-JSON oracle for incremental budgets, independent of size arithmetic."""
import base64
import copy
import hashlib
import importlib
import json
from pathlib import Path
import sys
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
IS_COPY_WORKER = '--copy-worker' in sys.argv
if IS_COPY_WORKER:
    COPY = sys.argv.pop()
    assert COPY in ('wps', 'et')
    scripts = ROOT / 'skills' / COPY / 'scripts'
    sys.path.insert(0, str(scripts))
    read_view = importlib.import_module('et_page_view' if COPY == 'et' else 'wps_read_view')
    access = importlib.import_module(f'{COPY}_access')
    assert Path(read_view.__file__).resolve() == scripts / ('et_page_view.py' if COPY == 'et' else 'wps_read_view.py')
    assert Path(access.__file__).resolve() == scripts / f'{COPY}_access.py'

def canonical(value):
    return json.dumps(value, ensure_ascii=False, default=str, allow_nan=False, separators=(',', ':'))


class BudgetOracleTests(unittest.TestCase):
    def inputs(self):
        text = '中😀"\\\n\t' + ''.join(chr(i) for i in range(32))
        # Projection layer may see strings with JSON escapes; no claim these control
        # characters are valid new OOXML source text. No parser validation is bypassed.
        source = {'status': 'partial', 'partial': True, 'issues': [{'code': 'synthetic', 'message': 'not a full format claim'}],
                  'reading_assessment': {'completeness': 'partial'},
                  'sheets': [{'name': 'Data', 'cells': {f'A{i}': {'type': 'text', 'value': text * (1 + i % 3)} for i in range(1, 21)}}]}
        return source

    def check_oracle(self):
        source = self.inputs()
        def invoke(budget, cursor=None):
            return read_view.project(source, b'input bytes', {}, page_size=100, max_chars=budget, cursor=cursor)
        whole = invoke(2000000)
        all_items = whole['items']
        binding = hashlib.sha256(canonical(whole['scope']).encode()).hexdigest()
        def candidate(count):
            value = copy.deepcopy(whole)
            value.update(items=all_items[:count], returned_items=count, truncated=count < len(all_items), next_cursor=None)
            if 'has_more' in value:
                value['has_more'] = value['truncated']
            if value['truncated']:
                token = {'source': whole['source_sha256'], 'scope': binding, 'next': count, 'revision': whole['projection_revision']}
                value['next_cursor'] = base64.urlsafe_b64encode(canonical(token).encode()).decode()
            return value
        # Test exact boundaries and adjacent budgets, including counter digit changes
        # and the final cursor disappearing. The oracle serializes complete candidates.
        budgets = {512, 700, 1000, 1500, 2500, 5000, 10000}
        for count in (0, 1, 2, 9, 10, 19, 20):
            size = len(canonical(candidate(count))) + 1
            budgets.update((size - 1, size, size + 1))
        for budget in sorted(x for x in budgets if x >= 512):
            expected = None
            if len(canonical(candidate(len(all_items)))) + 1 <= budget:
                # A final page drops its cursor and may fit although an earlier
                # prefix does not. Check it independently, before prefix fitting.
                expected = candidate(len(all_items))
            elif len(canonical(candidate(0))) + 1 <= budget:
                for count in range(1, len(all_items) + 1):
                    value = candidate(count)
                    if len(canonical(value)) + 1 > budget:
                        break
                    expected = value
            with self.subTest(budget=budget):
                if expected is None:
                    with self.assertRaises((ValueError, access.ParseError)):
                        invoke(budget)
                else:
                    actual = invoke(budget)
                    self.assertEqual(actual, expected)
                    self.assertLessEqual(len(canonical(actual)) + 1, budget)
                    self.assertEqual(json.loads(canonical(actual))['returned_items'], len(actual['items']))
        self.assertGreater(len(canonical(whole).encode('utf-8')), len(canonical(whole)))

    def test_wps_matches_canonical_budget_oracle_and_keeps_partial(self):
        self.check_oracle()

    def test_legacy_and_future_cursor_revisions_are_refused(self):
        source = self.inputs()
        def invoke(cursor=None):
            return read_view.project(source, b'input bytes', {}, page_size=1, cursor=cursor)
        first = invoke()
        token = json.loads(base64.urlsafe_b64decode(first['next_cursor']))
        for change in ('remove', 'future', 'float', 'bool'):
            altered = dict(token)
            if change == 'remove':
                del altered['revision']
            elif change == 'future':
                altered['revision'] += 1
            elif change == 'float':
                altered['revision'] = float(altered['revision'])
            else:
                altered['revision'] = True
            cursor = base64.urlsafe_b64encode(canonical(altered).encode()).decode()
            with self.subTest(change=change), self.assertRaises((ValueError, access.ParseError)):
                invoke(cursor)
        self.assertEqual(invoke(first['next_cursor'])['start'], 1)

    def test_cli_rejects_legacy_cursor_as_read_failure_with_json(self):
        with tempfile.TemporaryDirectory(prefix='read-view-cursor-') as directory:
            task = Path(directory)
            # Synthetic OOXML exercises ET's cursor protocol without importing
            # ET's BIFF modules into the isolated WPS runtime namespace.
            # A changed suffix is not counted as real WPS/ET format acceptance.
            fixture = (
                'from pathlib import Path; import sys; sys.path[:0] = sys.argv[1:]; '
                'from test_wps_ooxml_sheet import package; '
                """Path('data.et').write_bytes(package('<c r="A1"><v>1</v></c><c r="A2"><v>2</v></c>'))"""
            )
            scripts = ROOT / 'skills/et/scripts'
            subprocess.run([sys.executable, '-I', '-S', '-B', '-c', fixture, str(scripts), str(scripts / 'test')],
                           cwd=task, capture_output=True, check=True)
            command = [sys.executable, '-I', '-S', '-B', str(ROOT / 'skills/et/scripts/read_et.py'),
                       './data.et', '--page-size', '1']
            first = subprocess.run(command, cwd=task, capture_output=True, text=True, encoding='utf-8')
            self.assertIn(first.returncode, (0, 3))
            token = json.loads(base64.urlsafe_b64decode(json.loads(first.stdout)['next_cursor']))
            del token['revision']
            legacy = base64.urlsafe_b64encode(canonical(token).encode()).decode()
            rejected = subprocess.run(command + ['--cursor', legacy], cwd=task, capture_output=True, text=True, encoding='utf-8')
            self.assertEqual(rejected.returncode, 1)
            result = json.loads(rejected.stdout)
            self.assertIn('legacy cursor', result['message'])
            self.assertNotIn('items', result)

    def test_real_wps_text_cli_budget_and_continuation(self):
        with tempfile.TemporaryDirectory(prefix='wps-text-budget-') as directory:
            task = Path(directory)
            text = 'Hello bounded reading. ' * 40
            (task / 'input.wps').write_text('{\\rtf1\\ansi ' + text + '}', encoding='ascii')
            command = [sys.executable, '-I', '-S', '-B', str(ROOT / 'skills/wps/scripts/read_wps.py'), './input.wps',
                       '--reading-mode', 'standard']
            full = subprocess.run(command, cwd=task, capture_output=True, text=True, check=True)
            expected = json.loads(full.stdout)['text']
            parts = []
            cursor = None
            while True:
                args = command + ['--page-size', '31', '--max-output-chars', '12000']
                if cursor:
                    args += ['--cursor', cursor]
                result = subprocess.run(args, cwd=task, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertLessEqual(len(result.stdout), 12000)
                value = json.loads(result.stdout)
                parts.append(value['text'])
                cursor = value['next_cursor']
                if cursor is None:
                    break
            self.assertEqual(''.join(parts), expected)
            rejected = subprocess.run(command + ['--cursor', 'invalid'], cwd=task, capture_output=True, text=True)
            self.assertEqual(rejected.returncode, 1)
            self.assertEqual(json.loads(rejected.stdout)['status'], 'output_view_error')

    def test_content_and_full_cli_preserve_their_result_across_pages(self):
        # Both the default content projection and explicit full JSON have lossless transport.
        with tempfile.TemporaryDirectory(prefix='wps-maximum-budget-') as directory:
            task = Path(directory)
            payload = br'{\rtf1\ansi{\header Header \u20013?}Amount {\deleted 100}{\revised 200}}'
            (task / 'input.wps').write_bytes(payload)
            base_command = [sys.executable, '-I', '-S', '-B', str(ROOT / 'skills/wps/scripts/read_wps.py'), './input.wps']
            for profile in ([], ['--profile', 'full']):
                command = base_command + profile
                full = subprocess.run(command, cwd=task, capture_output=True, check=False)
                self.assertEqual(full.returncode, 3)
                expected = json.loads(full.stdout)
                self.assertEqual(expected['text'], 'Amount 200')
                if profile:
                    self.assertIn('100', expected['revision_content']['content']['text'])
                    self.assertTrue(any('Header' in (story.get('text') or '') for story in expected['related_stories']))
                else:
                    self.assertEqual(expected['schema_version'], 'wps_content_v1')
                    self.assertNotIn('revision_content', expected)
                    self.assertTrue(any('Header' in (story.get('text') or '') for story in expected['related_content']))
                pages, cursor, position = [], None, 0
                while True:
                    flags = ['--page-size', '401', '--max-output-chars', '4000', '--max-output-bytes', '4000']
                    proc = subprocess.run(command + flags + (['--cursor', cursor] if cursor else []),
                                          cwd=task, capture_output=True, check=False)
                    self.assertEqual(proc.returncode, 3)
                    self.assertLessEqual(len(proc.stdout), 4000)
                    self.assertLessEqual(len(proc.stdout.decode('utf-8')), 4000)
                    page = json.loads(proc.stdout)
                    self.assertEqual(page['schema_version'], 'wps_maximum_page_v1')
                    self.assertNotIn('text', page)
                    self.assertEqual(page['start'], position)
                    fragment = page['payload_fragment']
                    self.assertEqual(page['chunk_sha256'], hashlib.sha256(fragment.encode()).hexdigest())
                    position += len(fragment)
                    self.assertEqual(page['end'], position)
                    pages.append(page)
                    self.assertNotIn('next_cursor', page)
                    cursor = page['next_arguments'][-1] if page['has_more'] else None
                    if cursor is None:
                        break
                combined = ''.join(page['payload_fragment'] for page in pages)
                assembled = json.loads(combined)
                if profile:
                    self.assertEqual(assembled, expected)
                else:
                    # Inline content omits only fixed guidance. The complete paged
                    # payload retains it for compatibility with deployed cursors.
                    self.assertIn('scope', assembled)
                    self.assertEqual({k: v for k, v in assembled.items() if k != 'scope'}, expected)
                self.assertEqual(hashlib.sha256(combined.encode()).hexdigest(), pages[-1]['result_sha256'])
                self.assertFalse(pages[-1]['has_more'])
                self.assertEqual((task / 'input.wps').read_bytes(), payload)

    def test_wps_summary_does_not_sort_and_keeps_diagnostics(self):
        source = self.inputs()
        with patch.object(read_view, 'position', side_effect=AssertionError('Summary sorted cell coordinates')):
            summary = read_view.project(source, b'input bytes', {}, summary=True)
        self.assertEqual(summary['total_items'], 20)
        self.assertEqual(summary['issues'], source['issues'])
        self.assertEqual(summary['status'], 'partial')
        self.assertNotIn('items', summary)

    def test_wps_large_text_and_diagnostics_still_respect_actual_wire_budget(self):
        source = {'status': 'partial', 'issues': [{'code': 'synthetic', 'message': '中' * 300}], 'text': '😀\n"\\' * 100}
        cursor = None
        parts = []
        while True:
            result = read_view.project(source, b'text bytes', {}, cursor=cursor, page_size=100, max_chars=1200)
            self.assertLessEqual(len(canonical(result)) + 1, 1200)
            self.assertEqual(result['issues'], source['issues'])
            parts.append(result['text'])
            cursor = result['next_cursor']
            if cursor is None:
                break
        self.assertEqual(''.join(parts), source['text'])


class IsolatedCopyTests(unittest.TestCase):
    """Repository maintenance wrapper; both discovery and direct runs isolate imports."""

    def run_copy(self, selected):
        result = subprocess.run(
            [sys.executable, '-I', '-S', '-B', __file__, '--copy-worker', selected],
            capture_output=True, text=True, encoding='utf-8',
        )
        print('Isolated copy: ' + selected + '\n' + result.stdout + result.stderr, flush=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_wps_copy(self):
        self.run_copy('wps')

    def test_et_copy(self):
        self.run_copy('et')


def load_tests(loader, tests, pattern):
    # Do not instantiate the oracle in the parent or wrappers in a child.
    target = BudgetOracleTests if IS_COPY_WORKER else IsolatedCopyTests
    return loader.loadTestsFromTestCase(target)


if __name__ == '__main__':
    if IS_COPY_WORKER:
        sys.argv.remove('--copy-worker')
    unittest.main()
