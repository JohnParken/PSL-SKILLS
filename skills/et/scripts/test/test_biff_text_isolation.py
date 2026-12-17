#!/usr/bin/env python3
"""Synthetic BIFF5/8 text-boundary and encoding regressions."""
import struct
import sys
from types import SimpleNamespace
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from test_wps_biff8 import bof, cell, rec, string
from wps_biff8 import Reader, parse_stream


def workbook_with_sst(entries, references, *, continues=b'', unique=2):
    """Build a bounded BIFF8 workbook with caller-specified SST bytes."""
    sst = struct.pack('<ii', unique, unique) + entries
    globals_part = (bof() + rec(0x0022, b'\0\0') + rec(0x00E0, bytes(20))
                    + rec(0x00FC, sst) + continues)
    placeholder = rec(0x0085, struct.pack('<IBB', 0, 0, 0)
                       + string('S', True))
    sheet_offset = len(globals_part) + len(placeholder) + 4
    bound = rec(0x0085, struct.pack('<IBB', sheet_offset, 0, 0)
                + string('S', True))
    cells = b''.join(
        rec(0x00FD, cell(0, column) + struct.pack('<I', index))
        for column, index in enumerate(references)
    )
    sheet = bof(16) + rec(0x0081, bytes(2)) + cells + rec(10)
    return globals_part + bound + rec(10) + sheet


def legacy_workbook(codepage, value):
    """Build one strict BIFF5 Label cell with an explicit CodePage record."""
    globals_part = (rec(0x0809, struct.pack('<4H', 0x0500, 5, 0x0DBB, 1995))
                    + rec(0x0042, struct.pack('<H', codepage)))
    placeholder_name = bytes((1,)) + b'S'
    placeholder = rec(0x0085, struct.pack('<IBB', 0, 0, 0)
                       + placeholder_name)
    sheet_offset = len(globals_part) + len(placeholder) + 4
    bound = rec(0x0085, struct.pack('<IBB', sheet_offset, 0, 0)
                + placeholder_name)
    label = rec(0x0204, cell(0, 0)
                + struct.pack('<H', len(value)) + value)
    sheet = (rec(0x0809, struct.pack('<4H', 0x0500, 0x0010,
                                     0x0DBB, 1995))
             + label + rec(10))
    return globals_part + bound + rec(10) + sheet


class BiffTextIsolationTests(unittest.TestCase):
    def test_plain_invalid_utf16_keeps_slot_and_continue_text(self):
        bad = struct.pack('<HB', 2, 1) + b'\x00\xd8A\x00'
        later = string('后续中文')
        data = workbook_with_sst(bad, (0, 1, 0),
                                 continues=rec(0x003C, later))

        reader = Reader(data)
        result = reader.parse()

        self.assertEqual(reader.strings, [None, '后续中文'])
        self.assertEqual(reader.invalid_sst_indices, {0})
        cells = result['sheets'][0]['cells']
        self.assertEqual(cells['B1']['value'], '后续中文')
        self.assertEqual(cells['B1']['sst_index'], 1)
        self.assertNotIn('A1', cells)
        self.assertNotIn('C1', cells)
        codes = [issue['code'] for issue in result['issues']]
        self.assertIn('sst_invalid_utf16_text', codes)
        unresolved = next(issue for issue in result['issues']
                          if issue['code'] == 'sst_index_unresolved_omitted')
        self.assertEqual(unresolved['count'], 2)
        self.assertTrue(result['omissions_affect_cell_values'])
        self.assertEqual(result['recovery_summary']['actions']
                         ['unresolved_shared_string'], 2)

    def test_unreferenced_invalid_utf16_does_not_mark_cells_incomplete(self):
        bad = struct.pack('<HB', 2, 1) + b'\x00\xd8A\x00'
        entries = bad + string('后续中文')
        result = parse_stream(workbook_with_sst(entries, (1,)))

        cells = result['sheets'][0]['cells']
        self.assertEqual(cells['A1']['value'], '后续中文')
        self.assertEqual(cells['A1']['sst_index'], 1)
        self.assertEqual(result['cell_value_coverage'],
                         'complete_within_declared_sheets')
        self.assertFalse(result['omissions_affect_cell_values'])
        self.assertEqual(result['recovery_summary']['actions']
                         ['shared_string_text_unavailable'], 1)

    def test_invalid_sst_is_not_cached_for_shared_reuse(self):
        from et_compute import BiffWindow

        bad = struct.pack('<HB', 2, 1) + b'\x00\xd8A\x00'
        entries = bad + string('后续中文')
        data = workbook_with_sst(entries, (0, 1))
        book = SimpleNamespace(
            biff_sst=None,
            biff_wanted=None,
            records=None,
            stats={'biff_frames': 0, 'string_hits': 0, 'string_scans': 0},
        )
        window = BiffWindow('S', (1, 1, 1, 2), lazy=False)
        window.book = book

        Reader(data, cell_window=window).parse()

        self.assertIsNone(book.biff_sst)

    def test_invalid_utf16_with_rich_metadata_does_not_resynchronize(self):
        rich_bad = struct.pack('<HBH', 1, 9, 1) + b'\x00\xd8'
        rich_bad += struct.pack('<HH', 0, 0)
        entries = rich_bad + string('不得错位')
        result = parse_stream(workbook_with_sst(entries, (0, 1)))

        self.assertEqual(result['sheets'][0]['cells'], {})
        codes = [issue['code'] for issue in result['issues']]
        self.assertIn('global_record_validation_failed', codes)
        self.assertNotIn('sst_invalid_utf16_text', codes)
        self.assertTrue(result['omissions_affect_cell_values'])

    def test_truncated_utf16_character_boundary_does_not_recover(self):
        truncated = struct.pack('<HB', 2, 1) + b'\x00\xd8'
        result = parse_stream(workbook_with_sst(truncated, (0,), unique=1))

        self.assertEqual(result['sheets'][0]['cells'], {})
        codes = [issue['code'] for issue in result['issues']]
        self.assertIn('global_record_validation_failed', codes)
        self.assertNotIn('sst_invalid_utf16_text', codes)
        self.assertTrue(result['omissions_affect_cell_values'])

    def test_explicit_codepage_54936_decodes_gb18030_strictly(self):
        result = parse_stream(legacy_workbook(54936, '中文'.encode('gb18030')))

        self.assertEqual(result['text_encoding'], 'gb18030')
        self.assertEqual(result['sheets'][0]['cells']['A1']['value'], '中文')

    def test_unknown_codepage_and_malformed_gb18030_never_guess(self):
        unknown = parse_stream(legacy_workbook(9999, '中文'.encode('gb18030')))
        self.assertIsNone(unknown['text_encoding'])
        self.assertNotIn('A1', unknown['sheets'][0]['cells'])
        self.assertIn('biff5_codepage_unavailable',
                      [issue['code'] for issue in unknown['issues']])

        malformed = parse_stream(legacy_workbook(54936, b'\x81'))
        self.assertNotIn('A1', malformed['sheets'][0]['cells'])
        self.assertIn('biff5_record_omitted',
                      [issue['code'] for issue in malformed['issues']])
        self.assertTrue(malformed['omissions_affect_cell_values'])


if __name__ == '__main__':
    unittest.main()
