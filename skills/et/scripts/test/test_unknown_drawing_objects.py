"""Bounded unknown drawing data must not hide uncertain coverage.

Unknown OfficeArt atoms, containers and object types are retained raw with an
issue; later cells are still read. Structural framing refusals that would make
parsing unsafe remain hard errors (bounded depth/count/length).
"""
import json
import struct
import subprocess
import tempfile
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]
from test_wps_embedded_charts import GROUP, art, chart_workbook, DRAWING
from test_wps_cfb import synthetic_cfb
from test_wps_biff8 import rec, cell
from test_wps_biff8_drawing_notes import note_records, note_workbook
from read_et import read_bytes


class UnknownDrawingTests(unittest.TestCase):
    def read(self, stream, **options):
        return read_bytes(synthetic_cfb({'Workbook': stream}), **options)

    def test_unknown_atom_retains_cell_and_diagnostic(self):
        drawing = art(0xF002, art(0xF123, b'abc', 0))
        result = self.read(chart_workbook(drawing=drawing))
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(result['sheets'][0]['cells']['A2']['value'], 42)
        self.assertEqual(result['cell_value_coverage'], 'complete_within_declared_sheets')
        self.assertFalse(result['omissions_affect_cell_values'])
        issue = next(item for item in result['issues'] if item['code'] == 'unknown_officeart_atoms')
        self.assertEqual(issue['records'][0]['record_type'], '0xf123')
        self.assertEqual(issue['cell_value_impact'], 'none_within_stored_values')
        retained = next(item for item in result['uninterpreted_metadata']
                        if item['name'] == 'MsoDrawingOpaque')
        self.assertEqual(bytes.fromhex(retained['payload_hex']), drawing)

    def test_unknown_global_officeart_is_validated_and_retained(self):
        group = art(0xF000, art(0xF123, bytes(24), 0))
        stream = chart_workbook().replace(rec(0xEB, GROUP), rec(0xEB, group), 1)
        result = self.read(stream)
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(result['sheets'][0]['cells']['A2']['value'], 42)
        self.assertEqual(result['cell_value_coverage'], 'complete_within_declared_sheets')
        self.assertFalse(result['omissions_affect_cell_values'])
        issue = next(item for item in result['issues']
                     if item['code'] == 'unknown_officeart_atoms')
        self.assertEqual(issue['scope'], 'globals')
        self.assertEqual(issue['cell_value_impact'], 'none_within_stored_values')
        retained = next(item for item in result['uninterpreted_metadata']
                        if item['name'] == 'MsoDrawingGroupOpaque')
        self.assertEqual(bytes.fromhex(retained['payload_hex']), group)

    def test_corrupt_global_officeart_keeps_value_uncertainty(self):
        damaged_group = art(0xF000, art(0xF006, bytes(24), 15))
        stream = chart_workbook().replace(rec(0xEB, GROUP),
                                          rec(0xEB, damaged_group), 1)
        result = self.read(stream)
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(result['sheets'][0]['cells']['A2']['value'], 42)
        self.assertEqual(result['cell_value_coverage'],
                         'unverified_due_to_best_effort_salvage')
        self.assertTrue(result['omissions_affect_cell_values'])
        self.assertIn('drawing_group_invalid',
                      [item['code'] for item in result['issues']])

    def test_unknown_bounded_object_retains_later_cell(self):
        obj = (struct.pack('<4H', 0x0015, 18, 8, 1) + bytes(14)
               + struct.pack('<2H', 0, 0))
        result = self.read(chart_workbook(obj=obj, chart=b''))
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(result['sheets'][0]['cells']['A2']['value'], 42)
        self.assertEqual(result['opaque_objects'][0]['object_type_raw'], 8)
        self.assertEqual(result['cell_value_coverage'], 'complete_within_declared_sheets')
        self.assertFalse(result['omissions_affect_cell_values'])
        issue = next(item for item in result['issues']
                     if item['code'] == 'unknown_drawing_object')
        self.assertEqual(issue['cell_value_impact'], 'none_within_stored_values')
        retained = next(item for item in result['uninterpreted_metadata']
                        if item['name'] == 'ObjOpaque')
        self.assertEqual(bytes.fromhex(retained['payload_hex']), obj)

    def test_safe_unknown_metadata_leaves_external_biff_record_unconsumed(self):
        obj = (struct.pack('<4H', 0x0015, 18, 8, 1) + bytes(14)
               + struct.pack('<2H', 0, 0))
        drawing = art(0xF002, art(0xF123, b'abc', 0))
        external = rec(0x7777, b'outside')
        data = chart_workbook(drawing=drawing, obj=obj, chart=b'',
                              extra=external)
        result = self.read(data)
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(result['sheets'][0]['cells']['A2']['value'], 42)
        self.assertEqual(result['cell_value_coverage'],
                         'unverified_due_to_best_effort_salvage')
        self.assertTrue(result['omissions_affect_cell_values'])
        issues = {item['code']: item for item in result['issues']}
        self.assertEqual(issues['unknown_officeart_atoms']['cell_value_impact'],
                         'none_within_stored_values')
        self.assertEqual(issues['unknown_drawing_object']['cell_value_impact'],
                         'none_within_stored_values')
        self.assertEqual(issues['unknown_biff_record_salvaged']
                         ['cell_value_impact'], 'unknown')
        retained = next(item for item in result['uninterpreted_metadata']
                        if item['name'] == 'UnknownBIFFSalvaged'
                        and item['record_id'] == '0x7777')
        self.assertEqual(bytes.fromhex(retained['payload_hex']), b'outside')

    def test_short_cmo_and_missing_ftend_keep_value_uncertainty(self):
        short_cmo = struct.pack('<4H', 0x0015, 4, 8, 3)
        short_with_end = short_cmo + struct.pack('<2H', 0, 0)
        missing_ftend = struct.pack('<4H', 0x0015, 18, 8, 3) + bytes(14)
        for obj in (short_with_end, missing_ftend):
            with self.subTest(obj=obj.hex()):
                result = self.read(chart_workbook(obj=obj, chart=b''))
                self.assertEqual(result['status'], 'partial')
                self.assertEqual(result['sheets'][0]['cells']['A2']['value'], 42)
                self.assertEqual(result['cell_value_coverage'],
                                 'unverified_due_to_best_effort_salvage')
                self.assertTrue(result['omissions_affect_cell_values'])
                issue = next(item for item in result['issues']
                             if item['code'] == 'unknown_drawing_object')
                self.assertEqual(issue['cell_value_impact'], 'unknown')
                retained = next(item for item in result['uninterpreted_metadata']
                                if item['name'] == 'ObjOpaque')
                self.assertEqual(bytes.fromhex(retained['payload_hex']), obj)

    def test_macro_unknown_object_keeps_uncertainty_after_safe_drawing(self):
        macro_subrecord = struct.pack('<2H', 0x00F7, 0)
        unknown_obj = (struct.pack('<4H', 0x0015, 18, 8, 2)
                       + bytes(14) + macro_subrecord
                       + struct.pack('<2H', 0, 0))
        later_unknown_drawing = art(0xF002, art(0xF123, b'abc', 0))
        data = chart_workbook(drawing=DRAWING, obj=unknown_obj, chart=b'',
                              extra=rec(0xEC, later_unknown_drawing))
        result = self.read(data)
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(result['sheets'][0]['cells']['A2']['value'], 42)
        self.assertEqual(result['cell_value_coverage'],
                         'unverified_due_to_best_effort_salvage')
        self.assertTrue(result['omissions_affect_cell_values'])
        self.assertFalse(result['formulas_executed'])
        self.assertFalse(result['external_links_followed'])
        object_issue = next(item for item in result['issues']
                            if item['code'] == 'unknown_drawing_object')
        drawing_issue = next(item for item in result['issues']
                             if item['code'] == 'unknown_officeart_atoms'
                             and item.get('scope') != 'globals')
        self.assertEqual(object_issue['cell_value_impact'], 'unknown')
        self.assertEqual(drawing_issue['cell_value_impact'],
                         'none_within_stored_values')
        retained = next(item for item in result['uninterpreted_metadata']
                        if item['name'] == 'ObjOpaque')
        self.assertEqual(bytes.fromhex(retained['payload_hex']), unknown_obj)

    def test_unknown_drawing_root_cannot_validate_itself(self):
        drawing = art(0xF999, art(0xF123, b'abc', 0))
        result = self.read(chart_workbook(drawing=drawing))
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(result['sheets'][0]['cells']['A2']['value'], 42)
        self.assertEqual(result['cell_value_coverage'],
                         'unverified_due_to_best_effort_salvage')
        self.assertTrue(result['omissions_affect_cell_values'])
        self.assertTrue(any(item['code'] == 'drawing_frame_invalid'
                            for item in result['issues']))
        retained = next(item for item in result['uninterpreted_metadata']
                        if item['name'] == 'MsoDrawingOpaque')
        self.assertEqual(bytes.fromhex(retained['payload_hex']), drawing)

    def test_cli_partial_exit_and_budget(self):
        data = synthetic_cfb({'Workbook': chart_workbook(drawing=art(0xF002, art(0xF123, b'abc', 0)))})
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'input.et'
            path.write_bytes(data)
            process = subprocess.run([sys.executable, '-I', '-B',
                                      str(Path(__file__).resolve().parents[1] / 'read_et.py'), 'input.et'],
                                     cwd=directory, capture_output=True, text=True, check=False)
            self.assertEqual(process.returncode, 3)
            page = json.loads(process.stdout)
            self.assertFalse(page['has_more'])
            row2 = next(item for item in page['items'] if item['kind'] == 'row' and item['row'] == 2)
            self.assertEqual(row2['cells']['A']['v'], '42')
        with patch('wps_biff8.MAX_METADATA_BYTES', 10):
            result = read_bytes(data)
            self.assertEqual(result['status'], 'partial')
            self.assertEqual(result['sheets'][0]['cells']['A2']['value'], 42)
            self.assertIn('metadata_budget_truncated', [item['code'] for item in result['issues']])

    def test_bounded_unknown_container_preserves_before_and_after_cells(self):
        unknown = art(0xF123, art(0xF124, b'abc', 0))
        drawing = art(0xF002, unknown)
        before = rec(0x203, cell(0, 0) + struct.pack('<d', 17))
        stream = chart_workbook(drawing=drawing).replace(rec(0xEC, drawing), before + rec(0xEC, drawing), 1)
        result = self.read(stream)
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(result['sheets'][0]['cells']['A1']['value'], 17)
        self.assertEqual(result['sheets'][0]['cells']['A2']['value'], 42)
        self.assertEqual(result['cell_value_coverage'],
                         'complete_within_declared_sheets')
        self.assertFalse(result['omissions_affect_cell_values'])
        issue = next(item for item in result['issues'] if item['code'] == 'unknown_officeart_atoms')
        self.assertEqual([x['record_type'] for x in issue['records']], ['0xf123', '0xf124'])

    def test_unknown_note_container_in_fragmented_group(self):
        records = note_records()
        payload = bytearray(records[0][1])
        unknown = art(0xF123, art(0xF124, b'abc', 0))
        for offset in (4, 12, 20):
            size = struct.unpack_from('<I', payload, offset)[0]
            struct.pack_into('<I', payload, offset, size + len(unknown))
        payload[40:40] = unknown
        records[0] = (0xEC, bytes(payload))
        after = rec(0x203, cell(4, 0) + struct.pack('<d', 42.5))
        result = self.read(note_workbook(records, after=after))
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(result['sheets'][0]['cells']['A1']['value'], '00123')
        self.assertEqual(result['sheets'][0]['cells']['A5']['value'], 42.5)
        self.assertFalse(result['omissions_affect_cell_values'])
        self.assertEqual(result['cell_value_coverage'], 'complete_within_declared_sheets')
        self.assertEqual([x['record_type'] for x in result['note_drawings'][0]['unknown_officeart_records']],
                         ['0xf123', '0xf124'])
        issue = next(item for item in result['issues']
                     if item['code'] == 'unknown_officeart_atoms')
        self.assertEqual(issue['cell_value_impact'], 'none_within_stored_values')
        note_issue = next(item for item in result['issues']
                          if item['code'] == 'note_drawing_retained_opaque')
        self.assertEqual(note_issue['cell_value_impact'],
                         'none_within_stored_values')
        retained = [x for x in result['uninterpreted_metadata'] if x['name'] == 'MsoDrawingNoteFragmentOpaque']
        self.assertEqual(bytes.fromhex(retained[0]['payload_hex']), bytes(payload))
        with patch('wps_biff8.MAX_METADATA_BYTES', 10):
            result = self.read(note_workbook(records, after=after))
            self.assertEqual(result['status'], 'partial')
            self.assertEqual(result['sheets'][0]['cells']['A5']['value'], 42.5)

    def test_bad_lengths_container_depth_and_known_atom_type_remain_rejected(self):
        nested = art(0xF123, b'')
        for _ in range(17):
            nested = art(0xF123, nested)
        for drawing in (DRAWING[:-1], art(0xF002, art(0xF123, b'x', 15)),
                        art(0xF002, art(0xF008, b'', 15)), art(0xF002, nested)):
            with self.subTest(drawing=drawing.hex()[:24]):
                result = self.read(chart_workbook(drawing=drawing))
                self.assertEqual(result['status'], 'partial')
                self.assertEqual(result['sheets'][0]['cells']['A2']['value'], 42)
                self.assertEqual(result['cell_value_coverage'],
                                 'unverified_due_to_best_effort_salvage')
                self.assertTrue(result['omissions_affect_cell_values'])
                self.assertTrue([item for item in result['issues']
                                 if item['code'] in ('drawing_frame_invalid',
                                                     'unknown_officeart_atoms')])


if __name__ == '__main__':
    unittest.main()
