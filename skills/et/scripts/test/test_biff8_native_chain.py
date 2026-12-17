"""BIFF8 byte-level regressions for formulas and recoverable SST damage."""
from decimal import Decimal
from pathlib import Path
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from test_wps_biff8 import cell, formula, rec, special, workbook  # pylint: disable=wrong-import-position
from test_wps_biff8_drawing_notes import note_records, note_workbook  # pylint: disable=wrong-import-position
from test_wps_formula_groups import group, member  # pylint: disable=wrong-import-position
from wps_biff8 import parse_stream  # pylint: disable=wrong-import-position


def _frames(data):
    """Return physical BIFF record frame offsets and sizes."""
    output = []
    offset = 0
    while offset < len(data):
        kind, size = struct.unpack_from('<HH', data, offset)
        output.append((offset, kind, size))
        offset += 4 + size
    if offset != len(data):
        raise AssertionError('Fixture does not contain complete BIFF records')
    return output


def _record_offset(data, expected_kind):
    """Return a BIFF record's byte offset by its record identifier."""
    return next(offset for offset, kind, _size in _frames(data)
                if kind == expected_kind)


def _adjust_bound_offsets(data, previous_sheet_offset, delta):
    """Adjust worksheet pointers after a changed-length globals record."""
    for offset, kind, _size in _frames(data):
        if kind == 0x0085:
            current = struct.unpack_from('<I', data, offset + 4)[0]
            if current >= previous_sheet_offset:
                struct.pack_into('<I', data, offset + 4, current + delta)


def _replace_sst(data, payload, continues=()):
    """Replace the empty SST in a fixture and repair its sheet source offset."""
    sst_offset = _record_offset(data, 0x00FC)
    sst_size = struct.unpack_from('<H', data, sst_offset + 2)[0]
    bound_offset = _record_offset(data, 0x0085)
    sheet_offset = struct.unpack_from('<I', data, bound_offset + 4)[0]
    replacement = (rec(0x00FC, payload)
                   + b''.join(rec(0x003C, chunk) for chunk in continues))
    old_size = sst_size + 4
    changed = bytearray(data[:sst_offset] + replacement
                        + data[sst_offset + old_size:])
    delta = len(replacement) - old_size
    _adjust_bound_offsets(changed, sheet_offset, delta)
    return bytes(changed)


def _label_sst(row, column, string_index):
    return rec(0x00FD, cell(row, column) + struct.pack('<I', string_index))


def _ptg_ref(row, column):
    return b'\x44' + struct.pack('<HH', row, column | 0xC000)


def _ptg_int(value):
    return b'\x1e' + struct.pack('<H', value)


def _ptg_var_function(function_id, first_ref, digits):
    return (_ptg_ref(1, first_ref) + _ptg_int(digits) + b'\x22\x02'
            + struct.pack('<H', function_id))


def _issue_codes(result):
    return [item.get('code') for item in result.get('issues', ())]


class NativeBiff8ChainTests(unittest.TestCase):
    """Pin ordinary Formula text while preserving caches and failure bounds."""

    def test_saved_sort_order(self):
        """Retain complete sort settings without changing cell order or forgiving corrupt keys."""
        values = rec(0x0203, cell(0, 0) + struct.pack('<d', 2)) + rec(0x0203, cell(1, 0) + struct.pack('<d', 9))
        observed = bytes.fromhex('02000300000117522000430000')
        mixed = bytes.fromhex('00000101010041012d4e004200')
        for payload in (observed, mixed):
            result = parse_stream(workbook([rec(0x0090, payload) + values], strings=[]))
            self.assertFalse(result['omissions_affect_cell_values'])
            cells = result['sheets'][0]['cells']
            self.assertEqual([cells[ref]['value'] for ref in ('A1', 'A2')], [2, 9])
        for bad in (observed[:-1], observed + b'\0', observed[:5] + b'\x02' + observed[6:], bytes.fromhex('00000100000100d800'), observed[:-1] + b'\1'):
            result = parse_stream(workbook([rec(0x0090, bad) + values], strings=[]))
            self.assertTrue(result['omissions_affect_cell_values'])
            self.assertEqual(result['sheets'][0]['cells']['A2']['value'], 9)

    def test_formula_chain_transcribes_rounding_without_using_caches(self):
        """Transcribe supported formulas without changing stored caches."""
        formulas = (
            formula(1, 2, struct.pack('<d', 201), tokens=(
                _ptg_ref(1, 0) + _ptg_ref(1, 1) + b'\x05')),
            formula(1, 3, struct.pack('<d', 202), tokens=(
                _ptg_ref(1, 2) + b'\x1f' + struct.pack('<d', 0.13)
                + b'\x05')),
            formula(1, 4, struct.pack('<d', 203), tokens=(
                _ptg_ref(1, 3) + _ptg_int(2) + b'\x21'
                + struct.pack('<H', 27))),
            formula(1, 5, struct.pack('<d', 204), tokens=(
                _ptg_var_function(212, 4, 2))),
            formula(1, 6, struct.pack('<d', 205), tokens=(
                _ptg_var_function(213, 5, 0))),
            formula(1, 8, struct.pack('<d', 314), tokens=b'\x3a' + bytes(6)),
            formula(1, 7, special(0), tokens=
                    _ptg_var_function(212, 6, 2)),
        )
        result = parse_stream(workbook([b''.join(formulas)], strings=[]))
        cells = result['sheets'][0]['cells']
        expected = {
            'C2': '=(A2*B2)',
            'D2': '=(C2*0.13)',
            'E2': '=ROUND(D2,2)',
            'F2': '=ROUNDUP(E2,2)',
            'G2': '=ROUNDDOWN(F2,0)',
            'H2': '=ROUNDUP(G2,2)',
        }
        self.assertEqual({address: cells[address]['formula']['formula_text']
                          for address in expected}, expected)
        self.assertEqual([cells[address]['value'] for address in expected
                          if address != 'H2'],
                         [Decimal(value) for value in (201, 202, 203, 204,
                                                       205)])
        self.assertTrue(all(cells[address]['cache_status'] == 'unverified'
                            for address in ('C2', 'D2', 'E2', 'F2', 'G2',
                                            'I2')))
        self.assertEqual(cells['H2']['cache_status'], 'missing')
        self.assertIsNone(cells['H2']['value'])
        self.assertNotIn('formula_text', cells['I2']['formula'])
        self.assertEqual(cells['I2']['value'], Decimal(314))
        self.assertFalse(result['formulas_executed'])

    def test_shared_formula_group_remains_opaque(self):
        """Keep PtgExp groups opaque while retaining each saved cache."""
        result = parse_stream(workbook(
            [member(0) + group() + member(1)], strings=[]))
        cells = result['sheets'][0]['cells']
        self.assertNotIn('formula_text', cells['A1']['formula'])
        self.assertNotIn('formula_text', cells['A2']['formula'])
        self.assertEqual([cells[key]['value'] for key in ('A1', 'A2')],
                         [Decimal(42), Decimal(42)])
        self.assertIn('formula_group_expression_not_decoded',
                      _issue_codes(result))

    def test_chinese_rich_sst_continues_across_character_and_run_boundaries(self):
        """Decode Chinese text when its characters and rich runs continue."""
        sheet = _label_sst(0, 0, 0) + _label_sst(0, 1, 1)
        base = workbook([sheet], strings=[])
        runs = struct.pack('<HH', 0, 0)
        sst = (struct.pack('<II', 2, 2) + struct.pack('<HBH', 2, 9, 1)
               + '中'.encode('utf-16le'))
        continue_one = b'\x01' + '文'.encode('utf-16le') + runs[:2]
        continue_two = (runs[2:] + struct.pack('<HB', 1, 1)
                        + '后'.encode('utf-16le'))
        result = parse_stream(_replace_sst(
            base, sst, (continue_one, continue_two)))
        cells = result['sheets'][0]['cells']
        self.assertEqual(cells['A1']['value'], '中文')
        self.assertEqual(cells['B1']['value'], '后')
        self.assertEqual(result['shared_string_formatting'][0]['runs_raw_hex'],
                         runs.hex())
        self.assertFalse(result['formulas_executed'])

    def test_damaged_rich_utf16_and_bad_runs_keep_later_sst_entries(self):
        """Retain later strings when malformed text and run bounds are known."""
        sheet = _label_sst(0, 0, 0) + _label_sst(0, 1, 1)
        base = workbook([sheet], strings=[])
        run = struct.pack('<HH', 0, 0)
        damaged = (struct.pack('<II', 2, 2)
                   + struct.pack('<HBH', 1, 9, 1) + b'\x00\xd8')
        result = parse_stream(_replace_sst(
            base, damaged, (run + struct.pack('<HB', 1, 1)
                            + '后'.encode('utf-16le'),)))
        cells = result['sheets'][0]['cells']
        self.assertNotIn('A1', cells)
        self.assertEqual(cells['B1']['value'], '后')
        self.assertIn('sst_invalid_utf16_text', _issue_codes(result))
        self.assertIn('sst_index_unresolved_omitted', _issue_codes(result))

        bad_runs = (struct.pack('<II', 2, 2)
                    + struct.pack('<HBH', 2, 9, 2)
                    + '中文'.encode('utf-16le')
                    + struct.pack('<HHHH', 1, 0, 0, 1)
                    + struct.pack('<HB', 1, 1)
                    + '后'.encode('utf-16le'))
        recovered = parse_stream(_replace_sst(base, bad_runs))
        recovered_cells = recovered['sheets'][0]['cells']
        self.assertEqual(recovered_cells['A1']['value'], '中文')
        self.assertEqual(recovered_cells['B1']['value'], '后')
        self.assertIn('sst_invalid_format_runs_ignored',
                      _issue_codes(recovered))

    def test_date_format_merge_hidden_and_offset_use_native_records(self):
        """Keep native date, merge, hidden-row and offset metadata bounded."""
        for date_system in (0, 1):
            result = parse_stream(workbook(date_system=date_system))
            value = result['sheets'][0]['cells']['C2']
            self.assertEqual(result['date_system'],
                             '1904' if date_system else '1900')
            self.assertEqual(value['value'], Decimal('60.5'))
            self.assertEqual(value['number_format_id_raw'], 164)
            self.assertEqual(value['custom_format_raw'], 'yyyy-mm-dd')

        merged = rec(0x00E5, struct.pack('<5H', 1, 0, 1, 0, 1))
        row = bytearray(16)
        struct.pack_into('<4H', row, 0, 1, 0, 2, 300)
        struct.pack_into('<H', row, 12, 32)
        result = parse_stream(workbook(
            [rec(0x0203, cell(0, 0) + struct.pack('<d', 7))
             + merged + rec(0x0208, bytes(row))], strings=[]))
        sheet = result['sheets'][0]
        self.assertEqual(sheet['merges'][0]['range'], 'A1:B2')
        self.assertTrue(sheet['visibility']['rows'][0]['hidden_saved'])
        self.assertEqual(sheet['cells']['A1']['value'], Decimal(7))

        data = bytearray(workbook())
        bound_offset = next(offset for offset, kind, _size in _frames(data)
                            if kind == 0x0085)
        struct.pack_into('<I', data, bound_offset + 4, 1)
        broken_offset = parse_stream(bytes(data))
        self.assertIn('worksheet_offset_unmatched',
                      _issue_codes(broken_offset))

    def test_native_comment_records_return_text_without_applying_display(self):
        """Read note text but never apply its display or follow its target."""
        result = parse_stream(note_workbook(note_records(text='批注中文')))
        comments = result['sheets'][0]['comments']
        self.assertEqual(comments[0]['text'], '批注中文')
        self.assertEqual(comments[0]['author'], '作')
        self.assertFalse(comments[0]['display_applied'])
        self.assertFalse(comments[0]['target_followed'])


if __name__ == '__main__':
    unittest.main()
