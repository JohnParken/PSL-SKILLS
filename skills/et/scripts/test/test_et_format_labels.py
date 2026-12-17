"""Independent expected values for common ET number-format labels."""
from decimal import Decimal
from pathlib import Path
import sys
import unittest

SCRIPTS_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS_ROOT))
from wps_numeric import interpret_number


class TestEtFormatLabels(unittest.TestCase):
    """Check explicit date and prefixed-integer display formats."""

    def number(self, raw_value, format_code, date_system='1900'):
        return interpret_number(
            Decimal(raw_value), 164, format_code, date_system
        )

    def test_year_first_dates_keep_the_serial_date(self):
        cases = (
            ('yyyy/m/d', '2025-04-03', '2025/4/3'),
            ('yyyy-mm-dd', '2025-04-03', '2025-04-03'),
            ('yyyy.mm.dd', '2025-04-03', '2025.04.03'),
            (r'yyyy\-m\-d', '2025-04-03', '2025-4-3'),
            (r'yyyy\/mm\/dd', '2025-04-03', '2025/04/03'),
        )
        for format_code, expected_value, expected_display in cases:
            with self.subTest(format_code=format_code):
                result = self.number('45750', format_code)
                self.assertEqual(result['status'], 'interpreted')
                self.assertEqual(result['kind'], 'date')
                self.assertEqual(result['interpreted_value'], expected_value)
                self.assertEqual(result['display_text'], expected_display)

    def test_date_time_formats_use_full_iso_values(self):
        cases = (
            ('yyyy/m/d h:mm', '2025-04-03T12:00', '2025/4/3 12:00'),
            ('yyyy.mm.dd hh:mm:ss', '2025-04-03T12:18:00',
             '2025.04.03 12:18:00'),
            (r'yyyy\-mm\-dd hh\:mm', '2025-04-03T12:00',
             '2025-04-03 12:00'),
        )
        for format_code, expected_value, expected_display in cases:
            with self.subTest(format_code=format_code):
                result = self.number('45750.5' if ':ss' not in format_code else '45750.5125',
                                     format_code)
                self.assertEqual(result['status'], 'interpreted')
                self.assertEqual(result['kind'], 'date_time')
                self.assertEqual(result['interpreted_value'], expected_value)
                self.assertEqual(result['display_text'], expected_display)

    def test_year_month_labels_do_not_replace_the_serial_day(self):
        cases = (
            ('yyyy-mm', '2025-04-03', '2025-04'),
            ('yyyy/mm', '2025-04-03', '2025/04'),
            ('yyyy年m月', '2025-04-03', '2025年4月'),
            ('yyyy年mm月', '2025-04-03', '2025年04月'),
            ('yyyy"年"mm"月"', '2025-04-03', '2025年04月'),
            ('yyyy"年"m"月"', '2025-04-03', '2025年4月'),
        )
        for format_code, expected_value, expected_display in cases:
            with self.subTest(format_code=format_code):
                result = self.number('45750', format_code)
                self.assertEqual(result['status'], 'interpreted')
                self.assertEqual(result['kind'], 'date')
                self.assertEqual(result['interpreted_value'], expected_value)
                self.assertEqual(result['display_text'], expected_display)

    def test_epoch_and_fictional_leap_day_guards_remain(self):
        before_epoch = self.number('0', 'yyyy-mm-dd')
        mac_epoch = self.number('0', 'yyyy-mm-dd', '1904')
        leap_day = self.number('60', 'yyyy年mm月', '1900')
        self.assertEqual(before_epoch['interpreted_value'], '1899-12-31')
        self.assertEqual(mac_epoch['interpreted_value'], '1904-01-01')
        self.assertEqual((leap_day['kind'], leap_day['interpreted_value']),
                         ('fictional_date', '1900-02-29'))
        self.assertEqual(leap_day['display_text'], '1900年02月')
        self.assertFalse(leap_day['valid_gregorian_date'])

    def test_invalid_or_ambiguous_date_shapes_stay_unknown(self):
        rejected = (
            'yyyy-mm/dd', 'yyyy/mm.dd', 'yyyy/mmm/d', 'yyyy/m/d h:mm:sss',
            'yyyy/m/d h:mm:ss', 'yyyy/mm/dd h:nn', 'yyyy+mm',
        )
        for format_code in rejected:
            with self.subTest(format_code=format_code):
                self.assertEqual(self.number('45750', format_code)['status'],
                                 'unknown')
        self.assertEqual(self.number('-1', 'yyyy-mm')['status'], 'unknown')
        self.assertEqual(self.number('45750', 'yyyy/mm', 'unknown')['status'],
                         'unknown')

    def test_bounded_quoted_prefix_pads_nonnegative_integers(self):
        value = Decimal('42')
        result = interpret_number(value, 164, '"京-"0000', '1900')
        self.assertEqual(result['status'], 'interpreted')
        self.assertEqual(result['kind'], 'number')
        self.assertEqual(result['interpreted_value'], '42')
        self.assertEqual(result['display_text'], '京-0042')
        self.assertEqual(value, Decimal('42'))

        two_digit = self.number('7', '"京-"00')
        self.assertEqual(two_digit['display_text'], '京-07')
        thirty_two_digits = self.number('8', '"京-"' + '0' * 32)
        self.assertEqual(thirty_two_digits['display_text'], '京-' + '0' * 31 + '8')

    def test_currency_literal_stays_in_currency_grammar(self):
        result = self.number('42', '"¥"0000')
        self.assertEqual(result['status'], 'interpreted')
        self.assertEqual(result['kind'], 'currency')
        self.assertEqual(result['display_text'], '¥0042')

    def test_prefix_padding_rejects_fraction_negative_and_unbounded_shapes(self):
        for raw_value in ('-42', '42.5'):
            with self.subTest(raw_value=raw_value):
                self.assertEqual(self.number(raw_value, '"京-"0000')['status'],
                                 'unknown')
        for format_code in (
            '"京-"' + '0' * 33,
            '"' + '京' * 33 + '"0000',
            '"京-"0000;0',
            '"京-"0000.00',
        ):
            with self.subTest(format_code=format_code):
                self.assertEqual(self.number('42', format_code)['status'],
                                 'unknown')


if __name__ == '__main__':
    unittest.main()
