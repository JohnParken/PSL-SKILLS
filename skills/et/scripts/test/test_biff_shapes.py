"""Exact passive BIFF drawing layouts and bounded text-box extraction."""
import struct
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parent),
                str(Path(__file__).resolve().parents[1])]
from test_wps_biff8 import cell, rec, workbook
from test_wps_cfb import synthetic_cfb
from test_wps_embedded_charts import GROUP, art
from read_et import read_bytes


def obj_record(object_type, identity, extra=b''):
    """Build an exact CMO plus supplied passive or adversarial subrecords."""
    cmo = struct.pack('<4H', 0x0015, 18, object_type, identity) + bytes(14)
    return cmo + extra + struct.pack('<2H', 0, 0)


def subrecord(kind, payload):
    return struct.pack('<2H', kind, len(payload)) + payload


def txo_record(text, run_bytes=16):
    units = len(text.encode('utf-16le')) // 2
    runs = run_bytes if units else 0
    return rec(0x01B6, bytes(10) + struct.pack('<2H', units, runs)
               + bytes(4))


def text_records(text, *, split=False, runs=16):
    encoded = text.encode('utf-16le')
    output = [txo_record(text, runs)]
    if encoded:
        if split and len(encoded) >= 4:
            split_at = 4
            output.extend((rec(0x003C, b'\x01' + encoded[:split_at]),
                           rec(0x003C, b'\x01' + encoded[split_at:])))
        else:
            output.append(rec(0x003C, b'\x01' + encoded))
        output.append(rec(0x003C, bytes(runs)))
    return b''.join(output)


def read_body(body, **options):
    stream = workbook(sheet_records=[body], extra_global=rec(0x00EB, GROUP))
    return read_bytes(synthetic_cfb({'Workbook': stream}), **options)


def numeric_cell(row, value):
    return rec(0x0203, cell(row, 0) + struct.pack('<d', value))


def issue(result, code):
    return next(item for item in result['issues'] if item['code'] == code)


def issue_codes(result):
    return [item.get('code') for item in result.get('issues', ())]


class BiffShapeTests(unittest.TestCase):
    def test_exact_passive_group_picture_and_scrollbar_layouts(self):
        scrollbar = (bytes(4) + struct.pack('<7hH', 3, 0, 10, 1, 2, 0, 12, 0))
        records = (
            obj_record(0, 1, subrecord(6, bytes(2))),
            obj_record(8, 2, subrecord(7, bytes(2))
                       + subrecord(8, bytes(2))),
            obj_record(17, 3, subrecord(0x000C, scrollbar)),
        )
        body = b''.join(rec(0x005D, item) for item in records)
        body += numeric_cell(0, 41)
        result = read_body(body)
        self.assertEqual(result['sheets'][0]['cells']['A1']['value'], 41)
        self.assertEqual([item['shape_kind']
                          for item in result['opaque_objects']],
                         ['group', 'picture', 'scrollbar'])
        self.assertFalse(result['omissions_affect_cell_values'])

    def test_invalid_or_formula_object_layouts_remain_uncertain(self):
        invalid_scroll = (bytes(4)
                          + struct.pack('<7hH', 2, 5, 4, 1, 1, 0, 12, 0))
        invalid_group = subrecord(6, bytes(3))
        formula_picture = subrecord(7, bytes(2)) + subrecord(8, bytes(2))
        formula_picture += subrecord(9, bytes(4))
        for obj in (obj_record(17, 1, subrecord(0x000C, invalid_scroll)),
                    obj_record(0, 2, invalid_group),
                    obj_record(8, 3, formula_picture)):
            with self.subTest(obj=obj.hex()):
                result = read_body(rec(0x005D, obj) + numeric_cell(0, 41))
                self.assertEqual(result['sheets'][0]['cells']['A1']['value'], 41)
                self.assertEqual(result['cell_value_coverage'],
                                 'unverified_due_to_best_effort_salvage')
                self.assertTrue(result['omissions_affect_cell_values'])
                self.assertEqual(issue(result, 'unknown_drawing_object')
                                 ['cell_value_impact'], 'unknown')

    def test_text_box_text_and_runs_are_bounded_and_separate(self):
        text = 'A😀中'
        shape_drawing = art(0xF002, art(0xF003,
                              art(0xF004, art(0xF00A, bytes(8), 0x22))))
        obj = obj_record(6, 9)
        body = (rec(0x00EC, shape_drawing) + rec(0x005D, obj)
                + text_records(text, split=True, runs=16)
                + numeric_cell(0, 41) + numeric_cell(1, 42))
        result = read_body(body)
        sheet = result['sheets'][0]
        self.assertEqual(sheet['cells']['A1']['value'], 41)
        self.assertEqual(sheet['cells']['A2']['value'], 42)
        self.assertEqual(sheet['text_boxes'], [{
            'text': text,
            'source': {'record_offset': next(
                item['offset'] for item in result['uninterpreted_metadata']
                if item['record_id'] == '0x1b6'), 'object_id': 9},
        }])
        self.assertEqual(result['opaque_objects'][0]['shape_kind'], 'text_box')
        self.assertEqual(result['recovery_summary']['actions']
                         ['drawing_text_extracted'], 1)
        self.assertNotIn('comments', sheet)
        self.assertNotIn('anchor_cell', sheet['text_boxes'][0])
        self.assertNotIn('hidden', sheet['text_boxes'][0])
        self.assertFalse(result['formulas_executed'])
        self.assertFalse(result['external_links_followed'])

    def test_empty_text_box_and_unrelated_record_are_not_swallowed(self):
        body = (rec(0x005D, obj_record(6, 1))
                + txo_record('')
                + rec(0x7777, b'unrelated')
                + numeric_cell(0, 41))
        result = read_body(body)
        self.assertEqual(result['sheets'][0]['text_boxes'][0]['text'], '')
        self.assertEqual(result['sheets'][0]['cells']['A1']['value'], 41)
        self.assertIn('unknown_biff_record_salvaged', issue_codes(result))
        self.assertTrue(result['omissions_affect_cell_values'])

    def test_text_box_obeys_reader_display_text_budget(self):
        body = (rec(0x005D, obj_record(6, 1))
                + text_records('text') + numeric_cell(0, 41))
        with patch('wps_biff8.MAX_DISPLAY_TEXT_UNITS', 2):
            result = read_body(body)
        self.assertEqual(result['sheets'][0]['text_boxes'], [])
        self.assertEqual(result['sheets'][0]['cells']['A1']['value'], 41)
        self.assertIn('display_text_budget_truncated', issue_codes(result))
        self.assertFalse(result['omissions_affect_cell_values'])

    def test_formula_duplicate_and_bad_continuations_do_not_extract(self):
        formula_text = obj_record(6, 1, subrecord(0x00F7, b''))
        valid_obj = obj_record(6, 2)
        invalid_text = txo_record('AB') + rec(0x003C, b'\x02AB')
        duplicate_obj = obj_record(6, 2)
        body = (rec(0x005D, formula_text) + txo_record('X')
                + rec(0x003C, b'\x01X') + rec(0x003C, bytes(16))
                + rec(0x005D, valid_obj) + invalid_text
                + rec(0x005D, duplicate_obj) + txo_record('Y')
                + rec(0x003C, b'\x01Y') + rec(0x003C, bytes(16))
                + numeric_cell(0, 41))
        result = read_body(body)
        self.assertEqual(result['sheets'][0]['cells']['A1']['value'], 41)
        self.assertEqual(result['sheets'][0]['text_boxes'], [])
        codes = issue_codes(result)
        self.assertIn('object_macro_or_link_not_executed', codes)
        self.assertIn('drawing_text_box_validation_failed', codes)
        self.assertIn('duplicate_drawing_object_id', codes)
        self.assertTrue(result['omissions_affect_cell_values'])
        self.assertFalse(result['formulas_executed'])

    def test_multifragment_internal_shape_fault_isolated(self):
        bad_shape = art(0xF002, art(0xF003,
                          art(0xF004, art(0xF006, bytes(2), 15))))
        split_at = len(bad_shape) // 2
        before = numeric_cell(0, 41)
        after = numeric_cell(1, 42)
        body = (before + rec(0x00EC, bad_shape[:split_at])
                + rec(0x00EC, bad_shape[split_at:]) + after)
        result = read_body(body)
        sheet = result['sheets'][0]
        self.assertEqual(sheet['cells']['A1']['value'], 41)
        self.assertEqual(sheet['cells']['A2']['value'], 42)
        self.assertIn('drawing_payload_isolated', issue_codes(result))
        self.assertFalse(result['omissions_affect_cell_values'])
        self.assertEqual(result['cell_value_coverage'],
                         'complete_within_declared_sheets')

    def test_unrelated_drawing_fault_or_nonvalue_boundary_stays_uncertain(self):
        unrelated_shape = art(0xF002, art(0xF003,
                               art(0xF006, bytes(2), 15)))
        after = numeric_cell(1, 42)
        for intervening in (b'', rec(0x7777, b'other')):
            with self.subTest(intervening=intervening.hex()):
                split = len(unrelated_shape) // 2
                body = (numeric_cell(0, 41)
                        + rec(0x00EC, unrelated_shape[:split])
                        + rec(0x00EC, unrelated_shape[split:])
                        + intervening + after)
                result = read_body(body)
                self.assertEqual(result['sheets'][0]['cells']['A1']['value'], 41)
                self.assertEqual(result['sheets'][0]['cells']['A2']['value'], 42)
                self.assertNotIn('drawing_payload_isolated', issue_codes(result))
                self.assertTrue(result['omissions_affect_cell_values'])


if __name__ == '__main__':
    unittest.main()
