# SPDX-License-Identifier: MIT
"""Conservative isolation of malformed shape subrecords from BIFF values."""
import struct
import sys
import unittest
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parent),
                str(Path(__file__).resolve().parents[1])]
from read_et import read_bytes
from test_wps_biff8 import cell, rec, workbook
from test_wps_cfb import synthetic_cfb
from test_wps_embedded_charts import GROUP, art, chart_workbook


def malformed_shape_drawing():
    """Return a bounded DgContainer with a truncated shape property atom."""
    opt = struct.pack('<HHI', 0, 0xF00B, 4) + b'x'
    shape = art(0xF004, opt)
    shape_group = art(0xF003, shape)
    return art(0xF002, shape_group)


def value_record(row, value):
    return rec(0x0203, cell(row, 0) + struct.pack('<d', value))


def drawing_workbook(drawing, after_records=b''):
    before = value_record(0, 17)
    body = before + rec(0x00EC, drawing) + after_records
    return workbook(sheet_records=[body], extra_global=rec(0x00EB, GROUP))


class DrawingIsolationTests(unittest.TestCase):
    def read(self, stream):
        return read_bytes(synthetic_cfb({'Workbook': stream}))

    def test_internal_shape_issue_isolated_between_stored_values(self):
        drawing = malformed_shape_drawing()
        result = self.read(drawing_workbook(drawing, value_record(1, 42)))

        self.assertEqual(result['status'], 'partial')
        self.assertEqual(result['sheets'][0]['cells']['A1']['value'], 17)
        self.assertEqual(result['sheets'][0]['cells']['A2']['value'], 42)
        self.assertEqual(result['cell_value_coverage'],
                         'complete_within_declared_sheets')
        self.assertFalse(result['omissions_affect_cell_values'])
        isolated = next(item for item in result['issues']
                        if item['code'] == 'drawing_payload_isolated')
        self.assertEqual(isolated['sheet'], '中文表1')
        self.assertEqual(isolated['cell_value_impact'],
                         'none_within_stored_values')
        self.assertTrue(any(item['code'] == 'drawing_frame_invalid'
                            for item in result['issues']))
        retained = next(item for item in result['uninterpreted_metadata']
                        if item['name'] == 'MsoDrawingOpaque')
        self.assertEqual(bytes.fromhex(retained['payload_hex']), drawing)
        summary = result['recovery_summary']
        self.assertEqual(summary['actions']['drawing_payload_isolated'], 1)
        self.assertFalse(summary['remaining_value_risk'])

    def test_invalid_officeart_root_length_keeps_global_value_risk(self):
        drawing = bytearray(malformed_shape_drawing())
        struct.pack_into('<I', drawing, 4, len(drawing) - 8 + 1)
        result = self.read(drawing_workbook(bytes(drawing), value_record(1, 42)))

        self.assertEqual(result['sheets'][0]['cells']['A2']['value'], 42)
        self.assertNotIn('drawing_payload_isolated',
                         [item['code'] for item in result['issues']])
        self.assertEqual(result['cell_value_coverage'],
                         'unverified_due_to_best_effort_salvage')
        self.assertTrue(result['omissions_affect_cell_values'])
        self.assertTrue(any(item['code'] in ('drawing_frame_invalid',
                                             'drawing_fragments_incomplete')
                            for item in result['issues']))

    def test_isolation_does_not_clear_an_independent_cell_omission(self):
        records = value_record(1, 42) + value_record(1, 99)
        result = self.read(drawing_workbook(malformed_shape_drawing(),
                                            records))

        self.assertIn('drawing_payload_isolated',
                      [item['code'] for item in result['issues']])
        self.assertEqual(result['cell_value_coverage'],
                         'unverified_due_to_best_effort_salvage')
        self.assertTrue(result['omissions_affect_cell_values'])
        self.assertTrue(any(item['code'] == 'duplicate_cell_omitted'
                            for item in result['issues']))

    def test_adjacent_object_chain_is_not_isolated(self):
        object_record = (struct.pack('<4H', 0x0015, 18, 8, 2) + bytes(14)
                         + struct.pack('<2H', 0, 0))
        records = rec(0x005D, object_record) + value_record(1, 42)
        result = self.read(drawing_workbook(malformed_shape_drawing(),
                                            records))

        self.assertNotIn('drawing_payload_isolated',
                         [item['code'] for item in result['issues']])
        self.assertEqual(result['cell_value_coverage'],
                         'unverified_due_to_best_effort_salvage')
        self.assertTrue(result['omissions_affect_cell_values'])

    def test_verified_unknown_drawing_metadata_is_counted_as_preserved(self):
        drawing = art(0xF002, art(0xF123, b'abc', 0))
        obj = (struct.pack('<4H', 0x0015, 18, 8, 2) + bytes(14)
               + struct.pack('<2H', 0, 0))
        result = self.read(chart_workbook(drawing=drawing, obj=obj, chart=b''))

        self.assertEqual(result['cell_value_coverage'],
                         'complete_within_declared_sheets')
        self.assertFalse(result['omissions_affect_cell_values'])
        self.assertEqual(
            result['recovery_summary']['actions']['drawing_metadata_preserved'],
            2)


if __name__ == '__main__':
    unittest.main()
