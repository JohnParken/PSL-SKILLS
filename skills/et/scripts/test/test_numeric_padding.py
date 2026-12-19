"""Regression coverage for trailing space alignment directives."""
from decimal import Decimal
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from wps_numeric import interpret_number


class NumericPaddingTests(unittest.TestCase):
    def test_padding(self):
        for code, display in [('0_ ', '12'), ('0.00_ ', '12.35')]:
            with self.subTest(code=code):
                result = interpret_number(Decimal('12.345'), 164, code, '1900')
                self.assertEqual(result['display_text'], display)
                self.assertEqual(result['format_code'], code)
                self.assertEqual(result['interpreted_value'], '12.345')
                self.assertTrue(result['source_value_unchanged'])
                self.assertTrue(result['alignment_omitted'])
                self.assertFalse(result['display_width_verified'])

    def test_unsupported_padding(self):
        for code in ['0_ ', '0.00_ ']:
            for invalid in [code + 'x', code[:-1], code.replace('_', r'\_')]:
                with self.subTest(code=invalid):
                    self.assertEqual(interpret_number(Decimal('1'), 164, invalid, '1900')['status'], 'unknown')


if __name__ == '__main__':
    unittest.main()
