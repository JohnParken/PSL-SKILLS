"""Synthetic boundary and decoding tests for MS-DOC list and table evidence."""

import struct
import sys
import unittest
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parents[1])]

from wps_access import ParseError
from wps_binary_fib import Region
from wps_review_lists import parse_lists
from wps_review_tables import decode_row


def _lvl(nfc=0, start_at=1, papx=b'\xAA\xBB', text=(0, ord('.')), chpx=b''):
    header = bytearray(28)
    struct.pack_into('<I', header, 0, start_at)
    header[4] = nfc
    header[6] = 1 if text and text[0] == 0 else 0
    header[15] = 0
    header[24] = len(chpx)
    header[25] = len(papx)
    body = b''.join(struct.pack('<H', item) for item in text)
    return bytes(header) + papx + chpx + struct.pack('<H', len(text)) + body


def _list_table(list_id=123, style_id=7, simple=True):
    lstf = bytearray(28)
    struct.pack_into('<i', lstf, 0, list_id)
    for index in range(9):
        struct.pack_into('<H', lstf, 8 + index * 2, style_id if index == 0 else 0x0FFF)
    lstf[26] = 1 if simple else 0
    return struct.pack('<H', 1) + bytes(lstf)


def _lfo_table(list_id=123, override_flags=0x10, start_at=5, override_level=None):
    lfo = bytearray(16)
    struct.pack_into('<i', lfo, 0, list_id)
    lfo[12] = 1 if override_flags else 0
    records = struct.pack('<I', 10)
    if override_flags:
        records += struct.pack('<IHH', start_at, override_flags, 0)
        if override_flags & 0x20:
            records += override_level
    return struct.pack('<I', 1) + bytes(lfo) + records


def _region(data, stream='0Table', base=0):
    return Region(data, stream, base)


def _old_border(width=4, kind=1, color=6, flags=0):
    return bytes((width, kind, color, flags))


def _new_border(width=4, kind=1):
    return bytes(4) + bytes((width, kind, 0, 0))


def _tc80(top=None, bottom=None):
    return (struct.pack('<HH', 0, 720) + (top if top is not None else bytes(4))
            + bytes(4) + (bottom if bottom is not None else bytes(4)) + bytes(4))


def _definition(columns=2, edges=(0, 720, 1440), tc80_records=()):
    return bytes((columns,)) + struct.pack('<' + 'h' * len(edges), *edges) + b''.join(tc80_records)


class ReviewListTests(unittest.TestCase):
    def test_negative_reference_start_override_and_paragraph_format(self):
        tail_bytes = _lvl() + b'other-owned-table'
        tail = _region(tail_bytes, base=30)
        resolver = parse_lists(
            _region(_list_table()), tail, _region(_lfo_table()), None)

        details = resolver.describe(-1, 0)
        style_id, papx = resolver.paragraph_formatting(-1, 0)

        self.assertEqual(details['status'], 'resolved')
        self.assertEqual(details['list_id'], 123)
        self.assertTrue(details['preserve_logical_indents'])
        self.assertEqual(details['start_at'], 5)
        self.assertEqual(details['nfc_name'], 'arabic')
        self.assertEqual(details['template_placeholders'], [{'position_1based': 1, 'level': 0}])
        self.assertEqual(resolver.level_bytes, len(_lvl()))
        self.assertLess(resolver.level_bytes, len(tail_bytes))
        self.assertEqual(style_id, 7)
        self.assertEqual(bytes(papx.data), b'\xAA\xBB')

    def test_formatting_override_replaces_level_and_marks_bullet(self):
        override = _lvl(nfc=0x17, start_at=8, papx=b'\xCC', text=(0x2022,))
        resolver = parse_lists(
            _region(_list_table()), _region(_lvl()),
            _region(_lfo_table(override_flags=0x20, override_level=override)), None)

        details = resolver.describe(1, 0)
        style_id, papx = resolver.paragraph_formatting(1, 0)

        self.assertEqual(details['nfc_name'], 'bullet')
        self.assertFalse(details['number_sequence'])
        self.assertEqual(details['start_at'], 8)
        self.assertEqual(details['applied_override']['formatting'], True)
        self.assertEqual(style_id, 7)
        self.assertEqual(bytes(papx.data), b'\xCC')

    def test_no_list_and_missing_reference_are_explicit(self):
        observed = []

        def note(code, location, **details):
            observed.append((code, location, details))

        resolver = parse_lists(_region(_list_table()), _region(_lvl()), None, note)

        self.assertEqual(resolver.describe(0xF801, 0)['status'], 'not_in_list')
        missing = resolver.describe(1, 0)
        self.assertEqual(missing['status'], 'missing')
        self.assertEqual(missing['diagnostics'][0]['code'], 'missing_lfo')
        self.assertEqual(observed[0][0], 'missing_lfo')

    def test_truncated_level_array_and_trailing_lfo_bytes_reject(self):
        with self.assertRaises(ParseError):
            parse_lists(_region(_list_table()), _region(_lvl()[:-1]), None, None)
        with self.assertRaises(ParseError):
            parse_lists(_region(_list_table()), _region(_lvl()),
                        _region(_lfo_table() + b'X'), None)

    def test_malformed_utf16_template_rejects_with_corrupt_parse_error(self):
        with self.assertRaises(ParseError) as caught:
            parse_lists(_region(_list_table()), _region(_lvl(text=(0xD800,))), None, None)

        self.assertEqual(caught.exception.status, 'corrupt')
        self.assertEqual(caught.exception.location['stream'], '0Table')


class ReviewTableTests(unittest.TestCase):
    def test_grid_optional_tc80_fallback_alignment_and_indent(self):
        table_borders = _new_border() * 6
        notes = []

        def note(code, location, **details):
            notes.append((code, location, details))

        result = decode_row([
            (0xD608, _region(_definition(tc80_records=(_tc80(top=b'\xFF' * 4),)))),
            (0xD613, _region(table_borders)),
            (0x548A, _region(struct.pack('<H', 1))),
            (0x9601, _region(struct.pack('<h', -120))),
            (0x9602, _region(struct.pack('<h', 20))),
            (0xD635, _region(b'\x00' * 5)),
        ], note, {'row': 2})

        self.assertEqual(result['status'], 'partial')
        self.assertEqual(result['column_count'], 2)
        self.assertEqual(result['widths'][0]['width']['twips'], 720)
        self.assertEqual(result['widths'][1]['width']['mm'], 12.7)
        self.assertEqual(result['tc80_count'], 1)
        self.assertEqual(result['cells'][1]['tc80_status'], 'default_tc80_by_spec')
        self.assertEqual(result['cells'][1]['borders']['top']['status'], 'table_fallback')
        self.assertTrue(result['cells'][0]['borders']['top']['nil'])
        self.assertEqual(result['table_alignment']['value'], 'center')
        self.assertEqual(result['table_indent']['left_origin']['twips'], -120)
        self.assertEqual(result['table_indent']['half_gap']['twips'], 20)
        self.assertEqual(result['unsupported_sprms'][0]['sprm'], '0xd635')
        self.assertEqual(notes[0][0], 'unsupported_table_sprm')

    def test_inline_modern_and_legacy_borders_override_absent_tc80(self):
        modern_override = bytes((0, 2, 0x11)) + _new_border(8, 3)
        legacy_override = bytes((1, 2, 0x02)) + _old_border(8, 3, 2)
        result = decode_row([
            (0xD608, _region(_definition(tc80_records=(_tc80(),)))),
            (0xD605, _region(b'\xFF' * 24)),
            (0xD62F, _region(modern_override)),
            (0xD620, _region(legacy_override)),
            (0x5400, _region(struct.pack('<H', 2))),
        ], None, {'row': 1})

        self.assertEqual(result['column_count'], len(result['cells']))
        self.assertEqual(result['cells'][1]['tc80_status'], 'default_tc80_by_spec')
        self.assertFalse(result['cells'][0]['borders']['top'].get('nil', False))
        self.assertEqual(result['cells'][1]['borders']['top']['source_sprm'], '0xd62f')
        self.assertEqual(result['cells'][1]['borders']['diagonal_top_left_to_bottom_right']['line_type'], 'double')
        self.assertEqual(result['cells'][1]['borders']['left']['source_sprm'], '0xd620')
        self.assertEqual(result['cells'][1]['borders']['left']['line_type'], 'double')
        self.assertTrue(result['table_borders']['edges']['top']['nil'])
        self.assertEqual(result['table_alignment']['value'], 'physical_right')

    def test_invalid_tdef_and_invalid_cell_range_reject(self):
        with self.assertRaises(ParseError):
            decode_row([(0xD608, _region(_definition(edges=(0, 720, 719))))], None, {})
        with self.assertRaises(ParseError):
            decode_row([
                (0xD608, _region(_definition())),
                (0xD62F, _region(bytes((0, 3, 1)) + _new_border())),
            ], None, {})

    def test_unbounded_operand_fails_closed(self):
        with self.assertRaises(ParseError):
            decode_row([(0xD613, _region(bytes(47)))], None, {'row': 3})


if __name__ == '__main__':
    unittest.main()
