"""Exercise split-ledger recovery and paged delivery through both installed CLI contracts."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from xml.etree import ElementTree
from zipfile import ZipFile

from test_compute_phase10 import workbook
import test_compute_phase4 as base


def fixture(task, suffix, count=2, delta=0, repeated=False):
    """Use identical sheet names, exact text IDs and independent workbook snapshots."""
    total = [('合同编号', '金额')]
    parts = [('合同编号', '流水号', '金额')]
    for number in range(count):
        key = f'{number:06}'
        total.append((key, 100))
        parts.extend([(key, '01', 40), (key, '01' if repeated else '02', 60 + (delta if number % 2 else -delta))])
    books = []
    refs = []
    for title, rows, end in [('合同', total, 'B'), ('支付', parts, 'C')]:
        path = task/(title+'.'+suffix)
        workbook(path, {'明细': (rows, {}, [])})
        area = f'A1:{end}{len(rows)}'
        refs.append(dict(file=path.name, sheet='明细', range=area, column='金额'))
        sheets = [dict(sheet='明细', regions=[dict(range=area, marker='合同编号', column='金额')])]
        books.append(dict(file=path.name, sha256=hashlib.sha256(path.read_bytes()).hexdigest(), sheets=sheets))
    return dict(workbooks=books, ledgers=[dict(total=refs[0], parts=[refs[1]], keys=['合同编号'], cardinality='one_to_many', line_keys=['流水号'])])


class SplitLedger(unittest.TestCase):
    """Check evidence, exit status and physical rows independently of the reader."""

    def invoke(self, task, provider, args, code=0):
        """Never accept an unexpectedly truncated or failed command."""
        cli = base.ROOT/'skills'/provider[0]/'scripts'/provider[1]
        env = {**os.environ, 'ROUTER_CONFIG_VARIABLES': json.dumps({'commonParam': [{'name': 'questionId', 'value': 'phase12-export'}]})}
        result = subprocess.run([sys.executable, '-I', '-B', str(cli), *args], cwd=task, capture_output=True, timeout=90, check=False, env=env)
        self.assertEqual(result.returncode, code, result.stdout[:600]+result.stderr[:800])
        self.assertLessEqual(len(result.stdout), 32768)
        self.assertFalse(list(task.glob('compute_work_*')))
        return json.loads(result.stdout) if code != 1 else None

    def batch(self, task, provider, plan, code=0, export=False):
        """Pass only bare file names, including the planned output."""
        (task/'plan.json').write_text(json.dumps(plan), encoding='utf-8')
        args = ['compute', '--batch', 'plan.json']
        if export:
            args.extend(['--output-differences', '待核.jsonl'])
        return self.invoke(task, provider, args, code)

    def test_bad_package(self):
        """A corrupt first file must not prevent a valid later file from being read."""
        for provider in base.PROVIDERS:
            with self.subTest(provider=provider), tempfile.TemporaryDirectory() as folder:
                task = Path(folder)
                plan = fixture(task, provider[2])
                first = plan['workbooks'][0]
                (task/first['file']).write_bytes(b'PK damaged')
                first['sha256'] = hashlib.sha256(b'PK damaged').hexdigest()
                del plan['ledgers']
                report = self.batch(task, provider, plan, 3)
                self.assertEqual([item['status'] for item in report['workbooks']], ['error', 'ok'])
                self.assertEqual(report['workbooks'][1]['sheets'][0]['regions'][0]['sum'], '200')

    def test_isolation(self):
        """A stale digest or missing file must never be treated as zero."""
        for provider in base.PROVIDERS:
            with self.subTest(provider=provider), tempfile.TemporaryDirectory() as folder:
                task = Path(folder)
                plan = fixture(task, provider[2])
                plan['workbooks'][1]['sha256'] = '0'*64
                plan['workbooks'].append(dict(plan['workbooks'][0], file='缺失.'+provider[2]))
                report = self.batch(task, provider, plan, 3)
                self.assertEqual([item['status'] for item in report['workbooks']], ['ok', 'error', 'error'])
                self.assertEqual(report['workbooks'][0]['sheets'][0]['regions'][0]['sum'], '200')
                self.assertEqual(report['ledgers'][0]['status'], 'unverified')
                self.batch(task, provider, plan, 1, True)
                self.assertFalse((task/'待核.jsonl').exists())

    def test_both_directions(self):
        """A valid split is not sufficient evidence for implicit or duplicate line keys."""
        for provider in base.PROVIDERS:
            with self.subTest(provider=provider), tempfile.TemporaryDirectory() as folder:
                task = Path(folder)
                plan = fixture(task, provider[2])
                self.assertEqual(self.batch(task, provider, plan)['ledgers'][0]['by_key']['matched'], 2)
                spec = plan['ledgers'][0]
                spec['total'], spec['parts'][0] = spec['parts'][0], spec['total']
                spec['cardinality'] = 'many_to_one'
                self.assertEqual(self.batch(task, provider, plan)['ledgers'][0]['by_key']['matched'], 2)
                del spec['line_keys']
                self.batch(task, provider, plan, 1)
                del spec['cardinality']
                self.assertEqual(self.batch(task, provider, plan, 3)['ledgers'][0]['by_key']['duplicate_keys'], 2)
                duplicate = fixture(task, provider[2], repeated=True)
                self.assertNotEqual(self.batch(task, provider, duplicate, 3)['ledgers'][0]['status'], 'balanced')

    def test_single_book_duplicate(self):
        """Business uncertainty must not mask evidence from fully readable worksheets."""
        for provider in base.PROVIDERS:
            with self.subTest(provider=provider), tempfile.TemporaryDirectory() as folder:
                task = Path(folder)
                path = task/('汇款.'+provider[2])
                workbook(path, {'流水': ([('批次', '凭证', '金额'), ('甲', '01', 10), ('甲', '01', 20)], {}, []),
                                '批次表': ([('批次', '金额'), ('甲', 30)], {}, [])})
                refs = [dict(sheet='流水', range='A1:C3', column='金额'), dict(sheet='批次表', range='A1:B2', column='金额')]
                sheets = [dict(sheet=ref['sheet'], regions=[dict(range=ref['range'], marker='批次', column='金额')]) for ref in refs]
                ledger = dict(total=refs[0], parts=refs[1:], keys=['批次'], line_keys=['凭证'], cardinality='many_to_one')
                plan = dict(file=path.name, sha256=hashlib.sha256(path.read_bytes()).hexdigest(), sheets=sheets, ledgers=[ledger])
                self.assertEqual(self.batch(task, provider, plan, 3)['ledgers'][0]['by_key']['duplicate_keys'], 1)
                report = self.batch(task, provider, plan, export=True)
                rows = self.invoke(task, provider, ['compute', *report['next_arguments']])['differences']
                self.assertEqual(len(rows), 3)
                self.assertTrue(all(row['source']['file'] == path.name and row['difference'] is None and row['kind'] == 'duplicate_key' for row in rows))
                self.invoke(task, provider, ['compute', '--cleanup', report['cleanup_manifest']])

    def test_empty_register(self):
        """A clean comparison must return an explicit empty page and clean up safely."""
        for provider in base.PROVIDERS:
            with self.subTest(provider=provider), tempfile.TemporaryDirectory() as folder:
                task = Path(folder)
                plan = fixture(task, provider[2])
                receipt = self.batch(task, provider, plan, export=True)
                self.assertEqual(receipt['difference_count'], 0)
                page = self.invoke(task, provider, ['compute', *receipt['next_arguments']])
                self.assertEqual(page['differences'], [])
                self.assertIsNone(page['next_arguments'])
                self.invoke(task, provider, ['compute', '--cleanup', receipt['cleanup_manifest']])
                self.assertFalse((task/'待核.jsonl').exists())

    def test_register(self):
        """Walk all pages, reject tampering, then check archive, cleanup and XLSX XML."""
        for provider in base.PROVIDERS:
            with self.subTest(provider=provider), tempfile.TemporaryDirectory() as folder:
                task = Path(folder)
                plan = fixture(task, provider[2], 100, 5)
                report = self.batch(task, provider, plan, 3)['ledgers'][0]
                self.assertEqual((report['difference'], report['by_key']['amount_mismatch']), ('0', 100))
                receipt = self.batch(task, provider, plan, export=True)
                self.assertEqual(receipt['difference_count'], 300)
                self.assertFalse(receipt['safe_for_automatic_handoff'])
                path = task/'待核.jsonl'
                raw = path.read_bytes()
                self.batch(task, provider, plan, 1, True)
                self.assertEqual(path.read_bytes(), raw)
                args = [*receipt['next_arguments'], '--limit', '37']
                rows = []
                while args:
                    page = self.invoke(task, provider, ['compute', *args])
                    self.assertEqual(page['start'], len(rows))
                    rows.extend(page['differences'])
                    args = page['next_arguments']
                self.assertEqual(len(rows), 300)
                self.assertEqual(len({(row['source']['file'], row['source']['row']) for row in rows}), 300)
                self.assertEqual({int(row['difference']) for row in rows}, {-5, 5})
                (task/'损坏.jsonl').write_bytes(raw.replace(b'000001', b'999999'))
                self.invoke(task, provider, ['compute', '--read-page', '损坏.jsonl', '--expected-sha256', receipt['sha256']], 1)
                publish = ['--from-compute', path.name, '--expected-sha256', receipt['sha256'],
                           '--ai-notice', '--output', '复核.xlsx', '--cleanup-manifest', receipt['cleanup_manifest']]
                self.invoke(task, base.PROVIDERS[1], publish, 1)
                publish[0] = '--from-differences'
                receipt = self.invoke(task, base.PROVIDERS[1], publish)
                self.assertTrue(receipt['archive_verified'] and receipt['source_cleanup_complete'])
                self.assertFalse(path.exists())
                with ZipFile(task/'复核.xlsx') as book:
                    sheet = ElementTree.fromstring(book.read('xl/worksheets/sheet1.xml'))
                    self.assertEqual(len(sheet.findall('.//{*}row')), 301)
                    self.assertIn('000001', ''.join(sheet.itertext()))
