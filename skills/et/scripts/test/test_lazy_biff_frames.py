"""Tests for lazy BIFF8 record framing and its independent count budgets."""
from array import array
from pathlib import Path
import struct
import sys
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
from wps_biff8_errors import EncryptedError, ResourceLimitError  # pylint: disable=wrong-import-position
from wps_biff8_records import (  # pylint: disable=wrong-import-position
    MAX_LAZY_RECORDS, frame_records)


def record(kind, payload=b''):
    """Build one physical BIFF frame."""
    return struct.pack('<HH', kind, len(payload)) + payload


def bof():
    """Build a frame with the BIFF8 BOF record kind."""
    return record(0x0809, bytes(16))


def cell_payload(row=0, column=0, body=b''):
    """Build a single-cell BIFF payload."""
    return struct.pack('<HHH', row, column, 0) + body


def mulrk_payload(row=0, first=0, cells=2, last=None):
    """Build a MulRk payload with a configurable encoded last column."""
    if last is None:
        last = first + cells - 1
    values = b''.join(struct.pack('<HI', index, index)
                      for index in range(cells))
    return struct.pack('<HH', row, first) + values + struct.pack('<H', last)


def mulblank_payload(row=0, first=0, cells=2, last=None):
    """Build a MulBlank payload with a configurable encoded last column."""
    if last is None:
        last = first + cells - 1
    values = b''.join(struct.pack('<H', index) for index in range(cells))
    return struct.pack('<HH', row, first) + values + struct.pack('<H', last)


def formula_payload(cached=1.0, tokens=b'\x1e\x01\x00', flags=0, chain=0,
                    column=0):
    """Build a BIFF8 formula with an explicit cached value and token stream."""
    return (cell_payload(column=column) + struct.pack('<d', cached)
            + struct.pack('<HIH', flags, chain, len(tokens)) + tokens)


class LazyBiffFrameTests(unittest.TestCase):
    """Exercise lazy framing compatibility and resource limits."""

    def frame(self, data, *, max_records=100):
        """Frame data lazily using the exact stream length."""
        return frame_records(data, max_stream_bytes=len(data),
                             max_records=max_records, lazy=True)

    def test_lazy_sequence_matches_eager_records_and_retains_tail(self):
        """Lazy indexing, iteration, slicing, and tails match eager output."""
        data = (bof() + record(0x0022, b'\x01\x00')
                + record(0x0203, cell_payload(body=bytes(8)))
                + record(0x00BD, mulrk_payload()) + b'\x11\x22\x33')
        eager = frame_records(data, max_stream_bytes=len(data), max_records=20)
        lazy = self.frame(data)

        self.assertIsInstance(lazy.offsets, array)
        self.assertEqual(lazy.offsets.typecode, 'I')
        self.assertEqual(lazy.offsets.itemsize, 4)
        self.assertIs(lazy.data, data)
        self.assertEqual(len(lazy), len(eager))
        self.assertEqual(list(lazy), eager)
        self.assertEqual(lazy[-1], eager[-1])
        self.assertEqual(lazy[-2:1:-1], eager[-2:1:-1])
        self.assertEqual(lazy[1:3], eager[1:3])
        self.assertEqual(lazy[::-1], eager[::-1])
        self.assertEqual(lazy.tail, eager.tail)
        self.assertEqual(lazy.tail_offset, eager.tail_offset)
        self.assertEqual(lazy.fixed_count, 2)
        with self.assertRaises(IndexError):
            _ = lazy[len(lazy)]
        with self.assertRaises(IndexError):
            _ = lazy[-len(lazy) - 1]

    def test_incomplete_header_and_payload_keep_exact_tail_offsets(self):
        """Incomplete headers and payloads remain exact opaque tails."""
        for suffix in (b'\x01\x02\x03', record(0x1234, b'abc')[:-1]):
            with self.subTest(suffix=suffix):
                data = bof() + suffix
                lazy = self.frame(data)
                self.assertEqual(lazy.tail, suffix)
                self.assertEqual(lazy.tail_offset, len(bof()))
                self.assertEqual(len(lazy), 1)

    def test_all_six_valid_cell_record_kinds_use_fixed_budget(self):
        """Each supported cell record kind is exempt from max_records."""
        data = (bof()
                + record(0x0203, cell_payload(body=bytes(8)))
                + record(0x027E, cell_payload(body=bytes(4)))
                + record(0x00FD, cell_payload(body=bytes(4)))
                + record(0x0201, cell_payload())
                + record(0x00BD, mulrk_payload())
                + record(0x00BE, mulblank_payload()))
        lazy = self.frame(data, max_records=1)
        self.assertEqual(len(lazy), 7)
        self.assertEqual(lazy.fixed_count, 6)

    def test_malformed_length_or_coordinate_counts_as_other_record(self):
        """Malformed candidate frames stay within the other-record budget."""
        invalid = (record(0x0203, cell_payload(body=bytes(7)))
                   + record(0x0201, cell_payload(column=256))
                   + record(0x00BD, mulrk_payload(first=0, cells=2, last=256)))
        data = bof() + invalid
        lazy = self.frame(data, max_records=4)
        self.assertEqual(lazy.fixed_count, 0)
        self.assertEqual(len(lazy), 4)
        with self.assertRaises(ResourceLimitError):
            self.frame(data + record(0x7777, b'x'), max_records=4)

    def test_fixed_and_other_record_budgets_are_independent(self):
        """Fixed frames do not consume the independent other-frame budget."""
        data = (bof() + record(0x0201, cell_payload())
                + record(0x0201, cell_payload(column=1))
                + record(0x7777, b'x'))
        lazy = self.frame(data, max_records=2)
        self.assertEqual(len(lazy), 4)
        self.assertEqual(lazy.fixed_count, 2)
        with self.assertRaises(ResourceLimitError):
            self.frame(data + record(0x7777, b'y'), max_records=2)

    def test_large_fixed_record_run_exceeds_default_record_budget(self):
        """A long fixed-cell run can exceed the legacy record limit."""
        fixed = record(0x0201, cell_payload())
        data = bof() + fixed * 100_001
        lazy = self.frame(data, max_records=1)
        self.assertEqual(len(lazy), 100_002)
        self.assertEqual(lazy.fixed_count, 100_001)
        self.assertEqual(lazy[-1][1], 0x0201)

    def test_large_simple_numeric_formula_run_exceeds_legacy_record_budget(self):
        """Strict standalone numeric formulas use the fixed-frame budget."""
        formula = record(0x0006, formula_payload())
        data = bof() + formula * 100_001
        lazy = self.frame(data, max_records=1)
        self.assertEqual(len(lazy), 100_002)
        self.assertEqual(lazy.fixed_count, 100_001)
        self.assertEqual(lazy[-1][1], 0x0006)

    def test_only_exact_standalone_numeric_formula_constants_are_fixed(self):
        """Complex, shared, mismatched, missing, and nonfinite caches stay eager."""
        exact_num = formula_payload(cached=1.5, tokens=b'\x1f' + struct.pack('<d', 1.5))
        simple = (formula_payload(), exact_num)
        for payload in simple:
            with self.subTest(payload=payload):
                lazy = self.frame(bof() + record(0x0006, payload), max_records=1)
                self.assertEqual(lazy.fixed_count, 1)

        string_cache = bytes((0, 0, 0, 0, 0, 0, 255, 255))
        nonfinite_cache = struct.pack('<d', float('inf'))
        complex_tokens = b'\x1e\x01\x00\x1e\x02\x00\x03'
        rejected = (
            formula_payload(tokens=complex_tokens, cached=3.0),
            formula_payload(tokens=b'\x1e\x01\x00', cached=2.0),
            formula_payload(flags=8),
            formula_payload(chain=1),
            formula_payload(tokens=b'\x1e\x01\x00', cached=0.0),
            formula_payload(column=256),
            cell_payload() + string_cache + struct.pack('<HIH', 0, 0, 3) + b'\x1e\x01\x00',
            cell_payload() + nonfinite_cache + struct.pack('<HIH', 0, 0, 3) + b'\x1e\x01\x00',
        )
        for payload in rejected:
            with self.subTest(payload=payload):
                lazy = self.frame(bof() + record(0x0006, payload), max_records=2)
                self.assertEqual(lazy.fixed_count, 0)
                with self.assertRaises(ResourceLimitError):
                    self.frame(bof() + record(0x0006, payload), max_records=1)

    def test_total_lazy_record_limit_is_hard_and_counts_mul_as_one(self):
        """The overall cap counts MulRk as one record, not many cells."""
        self.assertEqual(MAX_LAZY_RECORDS, 2_000_000)
        data = (bof() + record(0x00BD, mulrk_payload())
                + record(0x0201, cell_payload()))
        with patch('wps_biff8_records.MAX_LAZY_RECORDS', 3):
            lazy = self.frame(data, max_records=1)
            self.assertEqual(len(lazy), 3)
            self.assertEqual(lazy.fixed_count, 2)
            with self.assertRaises(ResourceLimitError):
                self.frame(data + record(0x0201, cell_payload(column=1)),
                           max_records=1)

    def test_encryption_stream_and_input_boundaries_remain_hard(self):
        """Encryption and original framing input limits remain hard errors."""
        with self.assertRaises(EncryptedError):
            self.frame(bof() + record(0x002F, b'\x00\x00'))
        self.assertEqual(len(self.frame(record(0x0809, bytes(17)))), 1)
        with self.assertRaises(ValueError):
            self.frame(b'not BIFF')
        with self.assertRaises(ValueError):
            self.frame(bof() + struct.pack('<HH', 0x7777, 8225))
        with self.assertRaises(ResourceLimitError):
            frame_records(bof(), max_stream_bytes=1, max_records=10, lazy=True)
        with self.assertRaises(ValueError):
            frame_records(bytearray(bof()), max_stream_bytes=100,
                          max_records=10, lazy=True)

    def test_default_mode_keeps_eager_budget_and_record_list_type(self):
        """Non-lazy calls retain the original eager record-list behavior."""
        data = bof() + record(0x0201, cell_payload())
        eager = frame_records(data, max_stream_bytes=len(data), max_records=2)
        self.assertIsInstance(eager, list)
        self.assertEqual(eager[1], (len(bof()), 0x0201, cell_payload()))
        with self.assertRaises(ResourceLimitError):
            frame_records(data + record(0x0201, cell_payload(column=1)),
                          max_stream_bytes=len(data) + 10, max_records=2)


if __name__ == '__main__':
    unittest.main()
