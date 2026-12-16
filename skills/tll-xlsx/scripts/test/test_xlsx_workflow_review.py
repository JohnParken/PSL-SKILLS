# SPDX-License-Identifier: MIT
"""Adversarial contract regressions for tll-xlsx in-process workflow."""
import contextlib
import copy
from decimal import Decimal
import io
import json
import os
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
import xlsx_workflow as workflow
from xlsx_workflow_runtime import read_request


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.case = fixtures.WorkflowTests()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.api = self.case.api
        self.plan = self.case.plan

    def cli(self, command='apply', plan=None, extra=()):
        argv = [command]
        if command == 'apply':
            argv.extend(['--output', 'filled.xlsx', '--audit', 'audit.json'])
        argv.extend(extra)
        stdin = SimpleNamespace(buffer=io.BytesIO(workflow.encode(self.plan if plan is None else plan).encode('utf-8')))
        output = io.StringIO()
        with patch.object(sys, 'stdin', stdin), contextlib.redirect_stdout(output):
            code = workflow.main(argv)
        return code, json.loads(output.getvalue())

    def stale_formula(self):
        Path('current.xlsx').unlink()
        self.case.book('current.xlsx', [['机构', '金额'], ['甲'], ['乙', 50]], {'B2': {'formula': '120+80'}})
        book = self.api.xlsx.Workbook.load('current.xlsx')
        part = book.sheets['Data']
        book.parts[part] = book.parts[part].replace(b'<f>120+80</f>', b'<f>120+80</f><v>999</v>')
        Path('current.xlsx').unlink()
        book._save_for_delivery('current.xlsx')
        self.plan['sources']['current'].update(sha256=self.case.digest('current.xlsx'), range='A1:B3')

    def test_formula_modes_are_isolated_and_order_independent(self):
        self.stale_formula()
        original = Path('current.xlsx').read_bytes()
        fresh = {**self.plan['sources']['current'], 'formulas': 'calculate'}
        saved = {**fresh, 'formulas': 'cached'}
        self.plan['metrics'] = [
            {'id': name, 'source': name, 'operation': 'sum', 'measure': 'B', 'basis': 'Compare computation policies'}
            for name in ('fresh', 'saved')
        ]
        self.plan['derived'] = []
        self.plan['target']['columns'] = [
            {'column': 'B', 'metric': 'fresh', 'unit': '元', 'period': '2026-10', 'decimals': 2},
            {'column': 'C', 'metric': 'saved', 'unit': '元', 'period': '2026-10', 'decimals': 2},
        ]
        for sources in ({'fresh': fresh, 'saved': saved}, {'saved': saved, 'fresh': fresh}):
            self.plan['sources'] = sources
            engine = workflow.Workflow(self.api)
            candidate, audit = engine.prepare(self.plan)
            self.assertEqual(candidate.cells['Data']['B2']['value'], Decimal(200))
            self.assertEqual(candidate.cells['Data']['C2']['value'], Decimal(999))
            self.assertEqual(audit['status'], 'partial')
            self.assertEqual(engine.books['current.xlsx'].cells['Data']['B2']['value'], Decimal(999))
            _, again = engine.prepare(self.plan)
            self.assertEqual(len(again['warnings']), 1)
        self.assertEqual(Path('current.xlsx').read_bytes(), original)

    def test_audit_plan_numeric_literals_roundtrip_without_coercion(self):
        number = Decimal('0.50000000000000000000000000000000001')
        self.plan['sources']['current']['filters'] = [{'column': 'B', 'op': 'gt', 'value': number}]
        candidate, report = workflow.Workflow(self.api).prepare(self.plan)
        restored = read_request(io.BytesIO(workflow.encode(report).encode('utf-8')))['plan']
        self.assertEqual(restored['sources']['current']['filters'][0]['value'], number)
        self.assertIsInstance(restored['sources']['current']['filters'][0]['value'], Decimal)
        again, _ = workflow.Workflow(self.api).prepare(restored)
        self.assertEqual(again.cells, candidate.cells)
        code, receipt = self.cli()
        self.assertEqual(code, 0)
        self.assertTrue(receipt['delivery_incomplete'])
        self.assertEqual(receipt['status'], 'validated')
        audit = json.loads(Path('audit.json').read_text(encoding='utf-8'), parse_float=Decimal)
        self.assertEqual(audit['plan']['sources']['current']['filters'][0]['value'], number)

    def test_audit_open_failure_reports_known_workbook_outcome(self):
        original_publish = workflow.publish_output_bytes

        def publish(path, raw):
            if path == Path('audit.json'):
                raise OSError('synthetic audit permission error')
            return original_publish(path, raw)

        with patch.object(workflow, 'publish_output_bytes', side_effect=publish):
            code, result = self.cli()
        self.assertEqual(code, 1)
        self.assertTrue(result['output_written'])
        self.assertFalse(result['audit_written'])
        self.assertEqual(result['verification'], 'workbook_and_inputs_passed')
        self.assertTrue(result['diagnostics']['output_exists'])
        self.assertFalse(result['diagnostics']['audit_exists'])
        self.assertEqual(result['archive_status'], 'failed')
        self.assertFalse(result['archive_attempted'])
        self.assertEqual(result['delivery']['reason_code'], 'delivery_not_ready')
        self.assertIn('final_output_not_published', result['delivery']['blocking_reasons'])

    def test_projection_does_not_mutate_complete_result(self):
        result = workflow.Workflow(self.api).inspect({'files': [{'path': 'current.xlsx'}] * 17})
        before = copy.deepcopy(result)
        projected = workflow.bounded_result(result, limit=12000)
        self.assertTrue(projected['projection_truncated'])
        self.assertEqual(result, before)
        self.assertEqual(workflow.bounded_result(result, limit=12000), projected)

    def test_non_target_additions_and_wrong_target_values_are_rejected(self):
        original_patch = self.api.xlsx.Workbook.patch
        for coordinate, message in [('F99', 'Non-target cells'), ('B2', 'Target value differs')]:
            def corrupt(book, spec, coord=coordinate):
                original_patch(book, spec)
                original_patch(book, {'sheets': [{'name': 'Data', 'cells': {coord: {'value': 999}}}]})

            with self.subTest(coordinate=coordinate), patch.object(self.api.xlsx.Workbook, 'patch', corrupt):
                with self.assertRaisesRegex(ValueError, message):
                    workflow.Workflow(self.api).apply(self.plan, 'filled.xlsx', 'audit.json')
            self.assertFalse(Path('filled.xlsx').exists())


if __name__ == '__main__':
    unittest.main()
