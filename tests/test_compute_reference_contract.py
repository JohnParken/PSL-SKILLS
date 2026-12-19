"""Exercise the documented query in both providers and check shared reference text."""
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

from test_compute_phase10 import workbook
from test_compute_phase4 import PROVIDERS, ROOT


class ComputeReferenceContract(unittest.TestCase):
    """Keep format-specific instructions separate from the shared query schema."""

    def test_shared_fields_and_routes(self):
        """Every provider must carry the same table and route directly to its supplements."""
        tables = []
        for provider, _, _ in PROVIDERS:
            root = ROOT / 'skills' / provider
            entry = (root / 'SKILL.md').read_text(encoding='utf-8')
            for name, markers in (
                ('compute-query', ('aggregates', 'safe_for_automatic_handoff', 'review_required', 'filter_unknown_rows')),
                ('compute-evidence', ('detail_blocks', '--business', '--trust', '--review')),
                ('compute-batch', ('--batch', 'by_key', 'cardinality', 'line_keys', '--output-differences')),
            ):
                self.assertIn(f'<skill-root>/references/{name}.md', entry)
                text = (root / 'references' / (name + '.md')).read_text(encoding='utf-8')
                for marker in markers:
                    self.assertIn(marker, text, (provider, name, marker))
                if name == 'compute-query':
                    table = [line for line in text.splitlines() if line.startswith('|')]
                    for field in ('sources', 'from', 'where', 'group_by', 'aggregates', 'pivot', 'derived', 'lookups'):
                        self.assertIn(f'`{field}`', '\n'.join(table))
                    tables.append(table)
        self.assertEqual(tables[0], tables[1])

    def test_et_handoff_guides(self):
        """Both guides must route from the entry without sending readers back to the same file."""
        for skill, guide, fields in (
            ('et', 'xlsx-handoff.md', ('et_transfer', 'cleanup_manifest', '--cleanup', '--output-pages')),
            ('tll-xlsx', 'et-and-tabular.md', ('on_missing_source', 'fill_rows', 'group_sum', '--continue-edit', 'verified_regions')),
        ):
            root = ROOT / 'skills' / skill
            ref = f'<skill-root>/references/{guide}'
            self.assertIn(ref, (root / 'SKILL.md').read_text(encoding='utf-8'))
            text = (root / 'references' / guide).read_text(encoding='utf-8')
            self.assertNotIn(f'`{ref}`', text)
            for field in (*fields, '--from-et-edit', '--et-plan', '--from-compute', 'et_sum_fill_v1'):
                self.assertIn(field, text, (skill, field))

    def test_documented_query(self):
        """Run the first JSON example unchanged against a full 500-row synthetic ledger."""
        for provider, script, extension in PROVIDERS:
            with self.subTest(provider=provider), tempfile.TemporaryDirectory() as directory:
                root = ROOT / 'skills' / provider
                guide = (root / 'references/compute-query.md').read_text(encoding='utf-8')
                query = json.loads(re.search(r'```json\n(.*?)\n```', guide, re.S)[1])
                path = Path(directory) / ('明细.' + extension)
                rows = [('编号', '机构', '金额')] + [(f'{index:05}', '甲行', index) for index in range(1, 501)]
                workbook(path, {'明细': (rows, {}, [])})
                original = path.read_bytes()
                for grouped in (False, True):
                    if grouped:
                        query['group_by'] = ['机构']
                    process = subprocess.run(
                        [sys.executable, '-I', '-B', str(root / 'scripts' / script), 'compute'],
                        cwd=directory, input=json.dumps(query), text=True, capture_output=True, timeout=30, check=False)
                    self.assertEqual(process.returncode, 0, process.stdout[:500] + process.stderr[:500])
                    groups = json.loads(process.stdout)['groups']
                    self.assertEqual(len(groups), 1)
                    if grouped:
                        self.assertEqual(groups[0]['key'], {'机构': '甲行'})
                    values = groups[0]['values']
                    self.assertEqual(values['合计']['raw'], '125250')
                    self.assertEqual(values['笔数']['raw'], 500)
                    self.assertEqual(path.read_bytes(), original)
                    self.assertEqual(list(Path(directory).iterdir()), [path])

    def test_monthly_change_example(self):
        """Execute the monthly example and distinguish schema errors from limits."""
        for provider, script, extension in PROVIDERS:
            with self.subTest(provider=provider), tempfile.TemporaryDirectory() as directory:
                root = ROOT / 'skills' / provider
                guide = (root / 'references/compute-query.md').read_text(encoding='utf-8')
                query = json.loads(next(line for line in guide.splitlines() if line.startswith('{') and '"period_change"' in line))
                path = Path(directory) / ('明细.' + extension)
                rows = [('更新日期', '金额'), ('2026-01-01', 100), ('2026-02-01', 120)]
                workbook(path, {'明细': (rows, {}, [])})
                command = [sys.executable, '-I', '-B', str(root / 'scripts' / script), 'compute']
                for streaming in (False, True):
                    request = dict(query, streaming=True) if streaming else query.copy()
                    for buckets, error in [(query['date_buckets'], None), ({}, 'date_buckets must be an array'), ([{}]*17, 'Too many date buckets')]:
                        request['date_buckets'] = buckets
                        proc = subprocess.run(command, cwd=directory, input=json.dumps(request), text=True, capture_output=True, timeout=30, check=False)
                        if error:
                            self.assertNotEqual(proc.returncode, 0)
                            self.assertIn(error, proc.stdout + proc.stderr)
                        else:
                            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                            groups = json.loads(proc.stdout)['groups']
                            self.assertEqual([item['values']['环比']['raw'] for item in groups], [None, '0.2'])
