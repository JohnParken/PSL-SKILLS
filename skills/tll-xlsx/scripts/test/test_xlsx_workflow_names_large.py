# SPDX-License-Identifier: MIT
"""Bounded name discovery and large-table workflow tests for tll-xlsx."""
from decimal import Decimal
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1]
TESTS = Path(__file__).resolve().parent
for p in (SCRIPTS, TESTS):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import test_xlsx_workflow as fixtures
from xlsx_workflow import Workflow, encode


class NameDiscoveryTests(unittest.TestCase):
    @staticmethod
    def workflow(names, partial=False):
        api = SimpleNamespace(metadata=lambda path, raw: {
            'sheet_names': names,
            'native': not partial,
            'source_status': 'partial' if partial else 'ok',
        })
        flow = Workflow(api)
        book = SimpleNamespace(cells=dict.fromkeys(names), wps_source_status='partial' if partial else 'ok')
        flow.snapshots['./book.xlsx'] = (b'', 'digest')
        flow.books['./book.xlsx'] = book
        return flow

    def test_ninth_and_continuation(self):
        names = ['Sheet' + str(i) for i in range(45)]
        flow = self.workflow(names)
        first = flow.names({'path': './book.xlsx'})
        second = flow.names({'path': './book.xlsx', 'offset': first['next_offset'], 'sha256': first['sha256']})
        self.assertEqual(first['names'] + second['names'], names)
        self.assertIsNone(second['next_offset'])

    def test_long_names_budget_partial(self):
        names = [str(i) + 'x' * 3000 for i in range(12)]
        flow = self.workflow(names, True)
        result = flow.names({'path': './book.xlsx', 'limit': 100})
        self.assertLess(len(encode(result)), 24000)
        self.assertGreater(result['next_offset'], 0)
        self.assertLess(result['next_offset'], 12)
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(result['names'], names[:result['next_offset']])

    def test_invalid_continuations(self):
        flow = self.workflow(['One'])
        for extra in (
            {'offset': 1}, {'offset': -1}, {'offset': True}, {'limit': 0},
            {'offset': 2, 'sha256': 'digest'}, {'sha256': 'changed'},
        ):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                flow.names({'path': './book.xlsx', **extra})


class LargeTableTests(unittest.TestCase):
    def setUp(self):
        self.case = fixtures.WorkflowTests()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.api = self.case.api

    def test_ten_thousand_composite_target_keys(self):
        self.case.book(
            'large.xlsx',
            [['机构', '编号', '金额']] + [['客户', str(i).zfill(6)] for i in range(10000)],
        )
        spec = {
            'path': 'large.xlsx',
            'sha256': self.case.digest('large.xlsx'),
            'sheet': 'Data',
            'range': 'A1:C10001',
            'header_rows': '1',
            'keys': ['A', 'B'],
            'columns': [{'column': 'C', 'metric': 'amount', 'unit': '元', 'period': '2026-10', 'decimals': 2}],
        }
        _, _, keys, _ = Workflow(self.api).target(spec)
        self.assertEqual(keys[2], (('text', '客户'), ('text', '000000')))
        self.assertEqual(keys[10001], (('text', '客户'), ('text', '009999')))

    def test_names_then_load_and_sha_mismatch(self):
        self.case.book('large.xlsx', [['机构', '金额']] + [[str(i), i] for i in range(100)])
        flow = Workflow(self.api)
        result = flow.names({'path': 'large.xlsx'})
        self.assertEqual(result['names'], ['Data'])
        self.assertEqual(flow.books, {})
        book = flow.load({'path': 'large.xlsx', 'sha256': result['sha256']})
        self.assertEqual(book.cells['Data']['B101']['value'], Decimal(99))
        with patch.object(self.api, 'metadata', wraps=self.api.metadata) as metadata:
            with self.assertRaisesRegex(ValueError, 'Source changed'):
                Workflow(self.api).names({'path': 'target.xlsx', 'sha256': '0' * 64})
        metadata.assert_not_called()


if __name__ == '__main__':
    unittest.main()
