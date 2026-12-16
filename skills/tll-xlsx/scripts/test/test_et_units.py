# SPDX-License-Identifier: MIT
"""Check explicit unit conversion, reconciliation, labels and precision boundaries."""
from decimal import Decimal, Inexact
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from xlsx_et_units import convert_cells, convert_sum_cells


class UnitTests(unittest.TestCase):
    """Unit metadata and numeric values must agree."""

    def setUp(self):
        self.cells = {'A1': dict(type='text', value='金额（元）'), 'A2': dict(type='number', value=Decimal('12345.67')),
                      'A3': dict(type='number', value=Decimal('-345.67')), 'A4': dict(type='number', value=Decimal('0'))}

    def test_exact_values_and_display(self):
        convert_cells(self.cells, {'金额（元）': dict(from_unit='元', to_unit='万元', decimals=2)})
        self.assertEqual(self.cells['A1']['value'], '金额（万元）')
        self.assertEqual(self.cells['A2']['value'], Decimal('1.234567'))
        self.assertEqual(self.cells['A2']['custom_format_raw'], '0.00')
        self.assertEqual(self.cells['A4']['value'], Decimal(0))
        self.assertEqual(sum(self.cells[ref]['value'] for ref in ('A2', 'A3', 'A4')), Decimal('1.2'))
        with self.assertRaises(ValueError):
            convert_cells(self.cells, {'金额（万元）': dict(from_unit='元', to_unit='万元')})

    def test_sum_alias_preserves_source_unit_checks(self):
        spec = dict(from_unit='元', to_unit='万元', label='金额（万元）')
        for field, target in [('收入（元）', '金额'), ('金额', '金额'), ('收入（元）', '金额（万元）')]:
            cells = {'A1': dict(type='text', value=target), 'A2': dict(type='number', value=Decimal('12500'))}
            convert_sum_cells(cells, {field: spec}, '收入（元）', [target])
            self.assertEqual(cells['A1']['value'], '金额（万元）')
            self.assertEqual(cells['A2']['value'], Decimal('1.25'))
        with self.assertRaises(ValueError):
            convert_sum_cells(self.cells, {'金额（元）': spec}, '收入（万元）', ['金额（元）'])
        with self.assertRaises(ValueError):
            convert_sum_cells(self.cells, {'收入（元）': spec, '金额（元）': spec}, '收入（元）', ['金额（元）'])

    def test_explicit_half_up(self):
        self.cells['A2']['value'] = Decimal('123450')
        convert_cells(self.cells, {'金额（元）': dict(from_unit='元', to_unit='万元', decimals=2, rounding='half_up')})
        self.assertEqual(self.cells['A2']['value'], Decimal('12.35'))

    def test_incompatible_and_ambiguous_units(self):
        for settings in (dict(from_unit='元', to_unit='吨'), dict(from_unit='元', to_unit='万元', label='金额'),
                         dict(from_unit='元', to_unit='万元', decimals=True), dict(from_unit='万元', to_unit='亿元')):
            with self.subTest(settings=settings), self.assertRaises(ValueError):
                convert_cells(self.cells, {'金额（元）': settings})

    def test_no_implicit_rounding(self):
        self.cells['A1']['value'] = '时长'
        with self.assertRaises(Inexact):
            convert_cells(self.cells, {'时长': dict(from_unit='秒', to_unit='分钟')})
