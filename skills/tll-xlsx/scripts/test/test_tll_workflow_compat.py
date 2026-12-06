# SPDX-License-Identifier: MIT
"""Compatibility tests for tll-xlsx (openpyxl 3.0.7) workflow template filling."""
from copy import copy
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[4]
TARGET_SCRIPTS = REPO_ROOT / 'skills' / 'tll-xlsx' / 'scripts'
COMMON_SCRIPTS = REPO_ROOT / 'skills' / 'tl-xlsx' / 'scripts'
sys.path.insert(0, str(COMMON_SCRIPTS))
sys.path.insert(0, str(TARGET_SCRIPTS))

import openpyxl
from xlsx_runtime_profile import OPENPYXL_REQUIRED, SKILL_NAME
from stdlib_xlsx import Workbook as CheckedWorkbook
from xlsx_workflow import Workflow


class TllWorkflowCompatTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='tll-xlsx-workflow-')
        self.previous = Path.cwd()
        os.chdir(self.temp.name)
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(os.chdir, self.previous)
        environment = patch.dict(os.environ, {'ROUTER_CONFIG_VARIABLES': '', 'DOCX_DEBUG_ROUTER_CONFIG': '0'})
        environment.start()
        self.addCleanup(environment.stop)

    @staticmethod
    def digest(path):
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()

    def test_runtime_profile_and_template_style_number_format_and_formula_recalc(self):
        self.assertEqual(SKILL_NAME, 'tll-xlsx')
        self.assertEqual(OPENPYXL_REQUIRED, '==3.0.7')

        CheckedWorkbook.create({'sheets': [{'name': 'Data', 'cells': {
            'A1': {'value': '机构'}, 'B1': {'value': '金额'},
            'A2': {'value': '000123'}, 'B2': {'value': 12},
            'A3': {'value': '乙'}, 'B3': {'value': 8},
        }}]}).save('source.xlsx')

        # Build a template with explicit cell style on B2 and a summary formula in B4.
        CheckedWorkbook.create({'sheets': [{'name': 'Data', 'cells': {
            'A1': {'value': '机构'}, 'B1': {'value': '余额'},
            'A2': {'value': '000123'}, 'B2': {'value': None, 'style': 4},
            'A3': {'value': '乙'},
            'A4': {'value': '合计'}, 'B4': {'formula': 'SUM(B2:B3)'},
        }}]}).save('target.xlsx')

        plan = {
            'schema_version': 'table_workflow_plan_v1',
            'sources': {'current': {
                'path': 'source.xlsx',
                'sha256': self.digest('source.xlsx'),
                'sheet': 'Data',
                'range': 'A1:B3',
                'header_rows': '1',
                'keys': [{'path': ['机构']}],
                'unit': '元',
                'period': '2026-12',
                'repeated_keys': 'aggregate',
            }},
            'target': {
                'path': 'target.xlsx',
                'sha256': self.digest('target.xlsx'),
                'sheet': 'Data',
                'range': 'A1:B3',
                'header_rows': '1',
                'keys': [{'path': ['机构']}],
                'columns': [{
                    'column': {'path': ['余额']},
                    'metric': 'current',
                    'unit': '元',
                    'period': '2026-12',
                    'decimals': 2,
                    'number_format': '0.00',
                }],
            },
            'metrics': [{'id': 'current', 'source': 'current', 'operation': 'sum',
                         'measure': {'path': ['金额']}, 'basis': '按机构汇总'}],
        }

        config = json.dumps({'commonParam': [{'name': 'questionId', 'value': 'tll-compat'}]})
        with patch.dict(os.environ, {'ROUTER_CONFIG_VARIABLES': config}):
            receipt = Workflow().apply(
                plan, 'filled.xlsx', 'audit.json',
                ai_notice=True, ai_notice_cell=('Data', 'D1'),
            )

        self.assertEqual(receipt['status'], 'validated')
        self.assertTrue(receipt['archive_verified'])
        self.assertTrue(receipt['same_turn_edit_ready'])
        self.assertEqual(receipt['ai_notice'], {'status': 'applied', 'sheet': 'Data', 'cell': 'D1'})

        # Verify style inheritance, number_format readback, and formula recalculation via openpyxl.
        orig = openpyxl.load_workbook('target.xlsx', data_only=False)
        gen_formulas = openpyxl.load_workbook('filled.xlsx', data_only=False)
        gen_values = openpyxl.load_workbook('filled.xlsx', data_only=True)
        self.addCleanup(orig.close)
        self.addCleanup(gen_formulas.close)
        self.addCleanup(gen_values.close)

        for attr in ('font', 'fill', 'border', 'alignment', 'protection'):
            self.assertEqual(copy(getattr(orig['Data']['B2'], attr)), copy(getattr(gen_formulas['Data']['B2'], attr)), attr)
        self.assertEqual(gen_formulas['Data']['B2'].number_format, '0.00')
        self.assertEqual(gen_formulas['Data']['B3'].number_format, '0.00')
        self.assertEqual(gen_values['Data']['B2'].value, 12)
        self.assertEqual(gen_values['Data']['B3'].value, 8)
        self.assertEqual(gen_formulas['Data']['B4'].value, '=SUM(B2:B3)')
        self.assertEqual(gen_values['Data']['B4'].value, 20)
        self.assertEqual(gen_values['Data']['D1'].value, '本内容由AI生成，仅供参考。')

        # Also verify via stdlib_xlsx readback.
        checked = CheckedWorkbook.load('filled.xlsx')
        self.assertEqual(checked.cells['Data']['B4']['value'], Decimal(20))
        audit = json.loads(Path('audit.json').read_text(encoding='utf-8'))
        self.assertEqual(audit['provider']['skill'], 'tll-xlsx')
        self.assertEqual([w['number_format'] for w in audit['writes']], ['0.00', '0.00'])

    def test_runtime_profile_supports_single_workbook_delivery_without_audit(self):
        CheckedWorkbook.create({'sheets': [{'name': 'Data', 'cells': {
            'A1': {'value': '机构'}, 'B1': {'value': '金额'},
            'A2': {'value': '000123'}, 'B2': {'value': 12},
            'A3': {'value': '乙'}, 'B3': {'value': 8},
        }}]}).save('single_source.xlsx')
        CheckedWorkbook.create({'sheets': [{'name': 'Data', 'cells': {
            'A1': {'value': '机构'}, 'B1': {'value': '余额'},
            'A2': {'value': '000123'}, 'B2': {'value': None, 'style': 4},
            'A3': {'value': '乙'},
            'A4': {'value': '合计'}, 'B4': {'formula': 'SUM(B2:B3)'},
        }}]}).save('single_target.xlsx')
        before = {
            name: Path(name).read_bytes()
            for name in ('single_source.xlsx', 'single_target.xlsx')
        }
        plan = {
            'schema_version': 'table_workflow_plan_v1',
            'sources': {'current': {
                'path': 'single_source.xlsx',
                'sha256': self.digest('single_source.xlsx'),
                'sheet': 'Data',
                'range': 'A1:B3',
                'header_rows': '1',
                'keys': [{'path': ['机构']}],
                'unit': '元',
                'period': '2026-12',
                'repeated_keys': 'aggregate',
            }},
            'target': {
                'path': 'single_target.xlsx',
                'sha256': self.digest('single_target.xlsx'),
                'sheet': 'Data',
                'range': 'A1:B3',
                'header_rows': '1',
                'keys': [{'path': ['机构']}],
                'columns': [{
                    'column': {'path': ['余额']},
                    'metric': 'current',
                    'unit': '元',
                    'period': '2026-12',
                    'decimals': 2,
                    'number_format': '0.00',
                }],
            },
            'metrics': [{'id': 'current', 'source': 'current', 'operation': 'sum',
                         'measure': {'path': ['金额']}, 'basis': '按机构汇总'}],
        }
        config = json.dumps({'commonParam': [{'name': 'questionId', 'value': 'tll-single-file'}]})
        with patch.dict(os.environ, {'ROUTER_CONFIG_VARIABLES': config}):
            receipt = Workflow().apply(
                plan, 'single_filled.xlsx', ai_notice=True, ai_notice_cell=('Data', 'D1'),
            )

        self.assertEqual(receipt['status'], 'validated')
        self.assertTrue(receipt['archive_verified'])
        self.assertTrue(receipt['same_turn_edit_ready'])
        self.assertFalse(receipt['audit_written'])
        self.assertNotIn('audit', receipt)
        self.assertNotIn('audit_sha256', receipt)
        self.assertNotIn('provenance', receipt)
        self.assertEqual(receipt['final_deliverables'], ['single_filled.xlsx'])
        self.assertEqual(receipt['ai_notice'], {'status': 'applied', 'sheet': 'Data', 'cell': 'D1'})

        formula_book = openpyxl.load_workbook('single_filled.xlsx', data_only=False)
        value_book = openpyxl.load_workbook('single_filled.xlsx', data_only=True)
        self.addCleanup(formula_book.close)
        self.addCleanup(value_book.close)
        self.assertEqual(formula_book['Data']['B2'].number_format, '0.00')
        self.assertEqual(formula_book['Data']['B4'].value, '=SUM(B2:B3)')
        self.assertEqual(value_book['Data']['B2'].value, 12)
        self.assertEqual(value_book['Data']['B3'].value, 8)
        self.assertEqual(value_book['Data']['B4'].value, 20)
        self.assertEqual(value_book['Data']['D1'].value, '本内容由AI生成，仅供参考。')
        self.assertFalse(Path('audit.json').exists())
        archive = Path('output/tll-single-file')
        self.assertEqual({path.name for path in archive.iterdir()}, {'single_filled.xlsx'})
        for name, raw in before.items():
            self.assertEqual(Path(name).read_bytes(), raw)


if __name__ == '__main__':
    unittest.main()
