"""Independent expected labels for common ET financial formats."""
from decimal import Decimal
from pathlib import Path
import sys
import unittest

SCRIPTS_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS_ROOT))
from wps_numeric import interpret_number


class TestEtFinancialLabels(unittest.TestCase):
    """Check accounting sections and literal financial unit suffixes."""

    def number(self, raw_value, format_code):
        return interpret_number(Decimal(raw_value), 164, format_code, '1900')

    def test_standard_financial_sections_round_and_select_by_sign(self):
        format_code = '#,##0.00;[Red](#,##0.00);"-"'
        cases = (
            ('1234.565', '1,234.57', 0, None),
            ('-1234.565', '(1,234.57)', 1, 'Red'),
            ('0', '-', 2, None),
        )
        for raw_value, expected_display, selected, expected_color in cases:
            with self.subTest(raw_value=raw_value):
                result = self.number(raw_value, format_code)
                self.assertEqual(result['status'], 'interpreted')
                self.assertEqual(result['display_text'], expected_display)
                self.assertEqual(result['selected_section'], selected)
                self.assertEqual(result.get('format_color_raw'), expected_color)
                self.assertEqual(result['interpreted_value'], raw_value)

    def test_quoted_units_are_labels_without_changing_numeric_value(self):
        for unit in ('万元', '亿元'):
            format_code = (
                f'#,##0.00"{unit}";[Red](#,##0.00"{unit}");"-"'
            )
            for raw_value, expected_display in (
                ('123456.789', f'123,456.79{unit}'),
                ('-123456.789', f'(123,456.79{unit})'),
            ):
                with self.subTest(unit=unit, raw_value=raw_value):
                    result = self.number(raw_value, format_code)
                    self.assertEqual(result['status'], 'interpreted')
                    self.assertEqual(result['display_text'], expected_display)
                    self.assertEqual(result['interpreted_value'], raw_value)

    def test_yen_sections_keep_currency_placement_and_negative_sign(self):
        format_code = '¥#,##0.00;(¥#,##0.00);"-"'
        positive = self.number('1234.565', format_code)
        negative = self.number('-1234.565', format_code)
        self.assertEqual(positive['display_text'], '¥1,234.57')
        self.assertEqual(negative['display_text'], '(¥1,234.57)')
        self.assertEqual(negative['interpreted_value'], '-1234.565')
        self.assertEqual(negative['currency_symbol'], '¥')

    def test_unsupported_literals_and_scaling_shapes_remain_unknown(self):
        unsupported = (
            '#,##0.00;(#,##0.00"千元");"-"',
            '#,##0.00;(#,##0.00)"万元"',
            '#,##0.00;(#,##0.00万元);"-"',
            '#,##0,,;(#,##0,,)',
        )
        for format_code in unsupported:
            with self.subTest(format_code=format_code):
                result = self.number('-1234.565', format_code)
                self.assertEqual(result['status'], 'unknown')
                self.assertNotIn('display_text', result)


if __name__ == '__main__':
    unittest.main()
