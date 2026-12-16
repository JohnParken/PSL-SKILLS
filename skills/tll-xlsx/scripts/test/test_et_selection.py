# SPDX-License-Identifier: MIT
"""Negative coverage tests for paired, snapshot-bound ET selections."""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stdlib_xlsx_input import address
from xlsx_et_selection import calculation_scope, plan_selection
from xlsx_wps_result import load_result_bytes

DIGEST = 'a' * 64
REQUEST = [{'sheet': '数据', 'headers': ['金额']}]


def source():
    cells = {'A1': {'type': 'text', 'value': '金额'}, 'B1': {'type': 'text', 'value': '说明'}, 'A2': {'type': 'number', 'value': '12'}}
    region = dict(sheet='数据', range=None, required_columns=['A'], status='complete')
    return dict(schema_version='ooxml_spreadsheet_readonly_v1', spreadsheet_parsed=True, date_system='1900',
                cell_count=3, sheets=[dict(name='数据', cells=cells)], status='partial', partial=True,
                omissions_affect_cell_values=True, cell_value_coverage='missing_formula_caches',
                value_integrity=dict(workbook_risk=False), recovery_summary=dict(remaining_value_risk=True, unlocated_risk=False),
                selection_coverage=dict(schema_version='et_selection_v1', source_sha256=DIGEST, requests=REQUEST, regions=[region]))


def consume(data, expected=(DIGEST, REQUEST)):
    return load_result_bytes(json.dumps(data).encode(), address, for_creation=True, expected_selection=expected)


class EtSelectionTests(unittest.TestCase):
    def test_proof_requires_original_pair_digest_request_and_matched_header(self):
        book = consume(source())
        self.assertEqual(book.verified_regions[0]['required_columns'], ['A'])
        self.assertFalse(book.auto_metadata)
        for expected in (None, (DIGEST, None), ('b' * 64, REQUEST), (DIGEST, [{'sheet': '数据', 'headers': ['说明']}])):
            with self.assertRaises(ValueError):
                consume(source(), expected)
        data = source()
        data['selection_coverage']['regions'][0]['required_columns'] = ['B']
        with self.assertRaises(ValueError):
            consume(data)

    def test_hidden_data_and_extra_cells_fail(self):
        for change in (dict(hidden_state=1), dict(visibility={'rows': [{'hidden_saved': True}]}), dict(truncated=True)):
            data = source()
            data['sheets'][0].update(change)
            with self.assertRaises(ValueError):
                consume(data)
        data = source()
        data['cell_count'] += 1
        data['sheets'][0]['cells']['B2'] = dict(type='text', value='不应发布')
        with self.assertRaises(ValueError):
            consume(data)

    def test_only_matching_isolated_drawing_can_be_accepted_automatically(self):
        data = source()
        del data['selection_coverage'], data['value_integrity']
        data.update(schema_version='biff8_readonly_v1', biff_parsed=True, omissions_affect_cell_values=False,
                    cell_value_coverage='complete_within_declared_sheets', issues_truncated=False,
                    recovery_summary=dict(remaining_value_risk=False), issues=[
                        dict(code='drawing_frame_invalid', sheet='数据', record_offset=100),
                        dict(code='drawing_payload_isolated', sheet='数据', record_offset=100, cell_value_impact='none_within_stored_values')])
        self.assertTrue(consume(data, None).auto_metadata)
        data['issues'][0]['record_offset'] = 110
        self.assertFalse(consume(data, None).auto_metadata)
        data['recovery_summary']['remaining_value_risk'] = True
        with self.assertRaises(ValueError):
            consume(data, None)

    def test_computed_scope_and_implicit_or_malformed_plans(self):
        with self.assertRaises(ValueError):
            calculation_scope({'source': dict(cell_value_coverage='missing_formula_caches', omissions_affect_cell_values=False)})
        self.assertIsNone(plan_selection([dict(sheet='数据')], [], 'a.et'))
        lookup = dict(sheet='数据', dimension='D', on={'编号': []}, select={'名称': '区域'})
        self.assertIsNone(plan_selection([dict(sheet='数据', sum='金额')], [lookup], 'a.et'))
