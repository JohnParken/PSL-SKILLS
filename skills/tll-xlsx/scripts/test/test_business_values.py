"""Tests for strict Chinese business-value conversions."""

from datetime import date, datetime
from decimal import Decimal
from importlib import import_module
from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
convert_business = import_module('xlsx_business_values').convert_business


class BusinessValueTests(unittest.TestCase):
    """Check accepted formats and strict rejection boundaries."""

    def test_blanks_are_preserved_for_every_mode(self):
        """Keep each supported blank representation unchanged."""
        for mode in ('yuan', 'percent', 'date_cn', 'period_cn', 'identifier'):
            for value in (None, '', '   '):
                with self.subTest(mode=mode, value=value):
                    self.assertEqual(convert_business(value, mode), value)

    def test_yuan_parses_exact_values_currency_units_and_parentheses(self):
        """Parse exact amounts with explicit units and accounting negatives."""
        cases = (
            (Decimal('123.4567890123456789012345'), Decimal('123.4567890123456789012345')),
            ('人民币1,234.50元', Decimal('1234.50')),
            ('￥1,234.50', Decimal('1234.50')),
            ('（人民币1,234.50万元）', Decimal('-12345000.00')),
            ('￥（1,200）元', Decimal('-1200')),
            ('1.25亿元', Decimal('125000000')),
        )
        for value, expected in cases:
            with self.subTest(value=value):
                self.assertEqual(convert_business(value, 'yuan'), expected)
        self.assertIsInstance(convert_business(123, 'yuan'), Decimal)

    def test_yuan_rejects_bad_grouping_placeholders_and_ambiguity(self):
        """Reject invalid amount syntax and unresolved values."""
        values = ('12,34', '￥12,34.00元', '人民币1万元元', '（-1）', '12元/吨', '—', '未知')
        for value in values:
            with self.subTest(value=value), self.assertRaises(ValueError):
                convert_business(value, 'yuan')
        with self.assertRaises(ValueError):
            convert_business(float('nan'), 'yuan')

    def test_percent_supports_ratio_and_percent_sign_exactly(self):
        """Normalize percent suffixes and retain explicit ratios."""
        cases = (
            (Decimal('0.1250'), Decimal('0.1250')),
            (Decimal('12'), Decimal('12')),
            ('12.50%', Decimal('0.1250')),
            ('-25％', Decimal('-0.25')),
        )
        for value, expected in cases:
            with self.subTest(value=value):
                self.assertEqual(convert_business(value, 'percent'), expected)
        for value in ('1,20%', '12%%', '12%增长'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                convert_business(value, 'percent')

    def test_date_cn_accepts_strict_iso_compact_chinese_and_date_values(self):
        """Validate calendar dates without rolling invalid days forward."""
        cases = (
            ('2024-02-29', '2024-02-29'),
            ('20240229', '2024-02-29'),
            ('2024年2月29日', '2024-02-29'),
            (date(2024, 2, 29), '2024-02-29'),
            (datetime(2024, 2, 29), '2024-02-29'),
        )
        for value, expected in cases:
            with self.subTest(value=value):
                self.assertEqual(convert_business(value, 'date_cn'), expected)
        for value in ('2023-02-29', '20240231', '2024年2月31日', '2024-2-01', '2024年2月'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                convert_business(value, 'date_cn')
        with self.assertRaises(ValueError):
            convert_business(datetime(2024, 2, 29, 12), 'date_cn')

    def test_period_cn_normalizes_months_quarters_and_dates(self):
        """Normalize explicit months, quarters and full dates."""
        cases = (
            ('2024年2月', '2024-02'),
            ('202402', '2024-02'),
            ('2024-02-29', '2024-02'),
            ('2024Q1', '2024-Q1'),
            ('2024-Q2', '2024-Q2'),
            ('2024年第四季度', '2024-Q4'),
            (date(2024, 2, 29), '2024-02'),
        )
        for value, expected in cases:
            with self.subTest(value=value):
                self.assertEqual(convert_business(value, 'period_cn'), expected)
        for value in ('2024-13', '202400', '2024-Q5', '20240231', '2024-02-31'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                convert_business(value, 'period_cn')

    def test_identifier_preserves_text_and_applies_only_simple_zero_masks(self):
        """Preserve text IDs and zero-pad safe numeric IDs."""
        self.assertEqual(convert_business('00123', 'identifier'), '00123')
        self.assertEqual(convert_business('00123', 'identifier', mask='0000'), '00123')
        self.assertEqual(convert_business(Decimal('123.00'), 'identifier', mask='00000'), '00123')
        self.assertEqual(convert_business(0, 'identifier', mask='0000'), '0000')
        for value in (1234567890123456, Decimal('1234567890123456'), Decimal('1.2'), -1, True):
            with self.subTest(value=value), self.assertRaises(ValueError):
                convert_business(value, 'identifier')
        for mask in ('0.00', '#000', '', '000' + '0' * 64):
            with self.subTest(mask=mask), self.assertRaises(ValueError):
                convert_business(12, 'identifier', mask=mask)
        with self.assertRaises(ValueError):
            convert_business('N/A', 'identifier')

    def test_modes_are_explicit_and_masks_do_not_cross_modes(self):
        """Reject unsupported modes and masks on other conversion kinds."""
        with self.assertRaises(ValueError):
            convert_business('1', 'unknown')
        with self.assertRaises(ValueError):
            convert_business('1', 'yuan', mask='000')


if __name__ == '__main__':
    unittest.main()
