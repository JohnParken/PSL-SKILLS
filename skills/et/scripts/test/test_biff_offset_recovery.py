"""Focused regressions for conservative BIFF8 worksheet offset recovery."""
from decimal import Decimal
from pathlib import Path
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_wps_biff8 import cell, rec, workbook
from wps_biff8 import parse_stream


def _framed_records(data):
    """Return complete frame offsets and fields from a synthetic workbook."""
    records = []
    offset = 0
    while offset + 4 <= len(data):
        kind, size = struct.unpack_from('<HH', data, offset)
        end = offset + 4 + size
        if end > len(data):
            break
        records.append((offset, kind, data[offset + 4:end]))
        offset = end
    return records


def _change_bound_offset(data, bound_index, value):
    """Patch one BoundSheet8 field without changing any frame lengths."""
    bounds = [offset for offset, kind, _payload in _framed_records(data)
              if kind == 0x0085]
    bound = bounds[bound_index]
    changed = bytearray(data)
    struct.pack_into('<I', changed, bound + 4, value)
    return bytes(changed)


def _change_first_bound_offset(data, value):
    """Patch the first BoundSheet8 field without changing any frame lengths."""
    return _change_bound_offset(data, 0, value)


def _first_sheet_offset(data):
    """Find the first framed BIFF8 worksheet BOF independently of the parser."""
    return next(offset for offset, kind, payload in _framed_records(data)
                if kind == 0x0809 and payload[2:4] == b'\x10\x00')


def _issue_codes(result):
    return [item.get('code') for item in result.get('issues', ())]


def _two_sheet_workbook():
    sheets = [
        rec(0x0203, cell(0, 0) + struct.pack('<d', 101)),
        rec(0x0203, cell(0, 0) + struct.pack('<d', 202)),
    ]
    return workbook(sheet_records=sheets, names=['S', 'T'])


class BiffOffsetRecoveryTests(unittest.TestCase):
    def test_unique_one_byte_offsets_recover_in_both_directions(self):
        base = _two_sheet_workbook()
        actual = _first_sheet_offset(base)
        for delta in (-1, 1):
            with self.subTest(declared_delta=delta):
                declared = actual + delta
                result = parse_stream(_change_first_bound_offset(base, declared))
                self.assertEqual(result['status'], 'partial')
                self.assertEqual(result['cell_value_coverage'],
                                 'complete_within_declared_sheets')
                self.assertEqual(result['sheets'][0]['read_status'], 'read')
                self.assertEqual(result['sheets'][0]['offset'], declared)
                self.assertEqual(result['sheets'][0]['recovered_offset'], actual)
                self.assertEqual(result['sheets'][0]['cells']['A1']['value'],
                                 Decimal(101))
                self.assertEqual(result['sheets'][1]['cells']['A1']['value'],
                                 Decimal(202))
                recovered = [item for item in result['issues']
                             if item.get('code') == 'worksheet_offset_recovered']
                self.assertEqual(len(recovered), 1)
                self.assertEqual(recovered[0]['sheet'], 'S')
                self.assertEqual(recovered[0]['declared_offset'], declared)
                self.assertEqual(recovered[0]['recovered_offset'], actual)
                summary = result.get('recovery_summary', {})
                self.assertEqual(summary.get('actions', {}).get(
                    'worksheet_offset_recovered'), 1)
                self.assertTrue(any(item.get('action') ==
                                    'worksheet_offset_recovered'
                                    and item.get('sheet') == 'S'
                                    for item in summary.get('examples', [])))
                self.assertNotIn('worksheet_offset_unmatched',
                                 _issue_codes(result))

    def test_far_and_header_offsets_remain_unread(self):
        base = _two_sheet_workbook()
        for declared in (1, 0xFFFFFF):
            with self.subTest(declared_offset=declared):
                result = parse_stream(_change_first_bound_offset(base, declared))
                self.assertEqual(result['sheets'][0]['read_status'], 'not_read')
                self.assertEqual(result['sheets'][0]['offset'], declared)
                self.assertEqual(result['sheets'][1]['cells']['A1']['value'],
                                 Decimal(202))
                self.assertIn('worksheet_offset_unmatched',
                              _issue_codes(result))
                self.assertNotIn('worksheet_offset_recovered',
                                 _issue_codes(result))

    def test_competing_plus_minus_one_declarations_bind_neither_sheet(self):
        base = _two_sheet_workbook()
        actual = _first_sheet_offset(base)
        changed = _change_bound_offset(base, 0, actual - 1)
        changed = _change_bound_offset(changed, 1, actual + 1)
        result = parse_stream(changed)
        self.assertEqual([sheet['read_status'] for sheet in result['sheets']],
                         ['not_read', 'not_read'])
        self.assertEqual([sheet['cells'] for sheet in result['sheets']],
                         [{}, {}])
        self.assertNotIn('worksheet_offset_recovered', _issue_codes(result))
        self.assertEqual(len([item for item in result['issues']
                             if item.get('code') ==
                             'unbound_worksheet_isolated']), 2)

    def test_unbound_complete_worksheet_isolated_from_other_sheets(self):
        base = _two_sheet_workbook()
        result = parse_stream(_change_first_bound_offset(base, 0xFFFFFF))
        self.assertEqual(result['sheets'][0]['read_status'], 'not_read')
        self.assertEqual(result['sheets'][1]['read_status'], 'read')
        self.assertEqual(result['sheets'][1]['cells']['A1']['value'],
                         Decimal(202))
        isolation = [item for item in result['issues']
                     if item.get('code') == 'unbound_worksheet_isolated']
        self.assertEqual(len(isolation), 1)
        label = isolation[0]['sheet']
        summary = result.get('recovery_summary', {})
        self.assertEqual(summary.get('actions', {}).get(
            'unbound_worksheet_isolated'), 1)
        self.assertTrue(any(item.get('action') == 'unbound_worksheet_isolated'
                            and item.get('sheet') == label
                            for item in summary.get('examples', [])))
        opaque = [item for item in result['uninterpreted_metadata']
                  if item.get('name') == 'UnboundWorksheetOpaque']
        self.assertTrue(opaque)
        self.assertTrue(any(item.get('record_id') == '0x203'
                            for item in opaque))


if __name__ == '__main__':
    unittest.main()
