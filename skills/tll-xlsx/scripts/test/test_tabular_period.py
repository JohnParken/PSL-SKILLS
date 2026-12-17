"""Direct contract tests for conservative reporting-period parsing."""
from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tabular_period import parse_period  # pylint: disable=wrong-import-position


class TabularPeriodTests(unittest.TestCase):
    """Check supported labels, unresolved meanings, and invalid calendars."""

    def assert_period(self, text, kind, start, end):
        """Assert the common valid period result shape."""
        result = parse_period(text)
        self.assertEqual(
            result,
            {
                'kind': kind,
                'start': start,
                'end': end,
                'review_required': False,
            },
        )

    def test_year_labels_accept_chinese_and_common_display_forms(self):
        """Map full-year labels to inclusive calendar-year boundaries."""
        expected = ('period', '2025-01-01', '2025-12-31')
        for label in ('2025年', '2025年度', '2025全年', '2025年全年', '二〇二五年'):
            with self.subTest(label=label):
                self.assert_period(label, *expected)

    def test_month_labels_accept_chinese_numerals_and_numeric_variants(self):
        """Resolve month labels using Gregorian month lengths."""
        cases = (
            ('2025年1月', '2025-01-01', '2025-01-31'),
            ('2025 年 02 月', '2025-02-01', '2025-02-28'),
            ('２０２５年１月份', '2025-01-01', '2025-01-31'),
            ('2025年十一月', '2025-11-01', '2025-11-30'),
            ('2025-01', '2025-01-01', '2025-01-31'),
            ('2025/2', '2025-02-01', '2025-02-28'),
            ('202502', '2025-02-01', '2025-02-28'),
        )
        for label, start, end in cases:
            with self.subTest(label=label):
                self.assert_period(label, 'period', start, end)

    def test_quarters_accept_chinese_arabic_and_q_notation(self):
        """Normalize Chinese quarter labels and compact Q notation."""
        cases = (
            ('2025年第一季度', '2025-01-01', '2025-03-31'),
            ('2025年第2季度', '2025-04-01', '2025-06-30'),
            ('2025年三季度', '2025-07-01', '2025-09-30'),
            ('2025年第四季度', '2025-10-01', '2025-12-31'),
            ('2025Q2', '2025-04-01', '2025-06-30'),
            ('2025-Q3', '2025-07-01', '2025-09-30'),
        )
        for label, start, end in cases:
            with self.subTest(label=label):
                self.assert_period(label, 'period', start, end)

    def test_half_year_and_first_three_quarters_have_inclusive_boundaries(self):
        """Resolve half-year and first-three-quarter report periods."""
        cases = (
            ('2025年上半年', '2025-01-01', '2025-06-30'),
            ('2025下半年', '2025-07-01', '2025-12-31'),
            ('2026年半年度', '2026-01-01', '2026-06-30'),
            ('2025年前三季度', '2025-01-01', '2025-09-30'),
            ('2025年1—3季度', '2025-01-01', '2025-09-30'),
            ('2025年第一季度至第三季度', '2025-01-01', '2025-09-30'),
        )
        for label, start, end in cases:
            with self.subTest(label=label):
                self.assert_period(label, 'period', start, end)

    def test_month_ranges_accept_punctuation_and_cross_year_ranges(self):
        """Accept common range separators and year-crossing month ranges."""
        cases = (
            ('2025年1—6月', '2025-01-01', '2025-06-30'),
            ('2025年1 至 6月', '2025-01-01', '2025-06-30'),
            ('2025年1月-6月', '2025-01-01', '2025-06-30'),
            ('2025-1~6', '2025-01-01', '2025-06-30'),
            ('2025年12月至2026年2月', '2025-12-01', '2026-02-28'),
            ('2025-12~2026-2', '2025-12-01', '2026-02-28'),
        )
        for label, start, end in cases:
            with self.subTest(label=label):
                self.assert_period(label, 'period', start, end)

    def test_cutoff_months_and_days_are_points(self):
        """Treat explicit dates and month/year ends as single points."""
        cases = (
            ('截至2025年6月末', '2025-06-30'),
            ('截至2025年6月', '2025-06-30'),
            ('截止2024年2月末日', '2024-02-29'),
            ('2024年3月末', '2024-03-31'),
            ('2020年末', '2020-12-31'),
            ('截至2025年6月30日', '2025-06-30'),
            ('截至2024-2-29', '2024-02-29'),
            ('20250630', '2025-06-30'),
        )
        for label, point in cases:
            with self.subTest(label=label):
                self.assert_period(label, 'point', point, point)

    def test_calendar_year_cumulative_candidates_require_review(self):
        """Flag a calendar-year start inferred from a cumulative label."""
        result = parse_period('2025年6月累计')
        self.assertEqual(result['kind'], 'cumulative')
        self.assertEqual(result['start'], '2025-01-01')
        self.assertEqual(result['end'], '2025-06-30')
        self.assertTrue(result['review_required'])
        self.assertIn('reason', result)

    def test_this_year_cumulative_uses_only_a_valid_explicit_base(self):
        """Resolve year-to-date only with a valid strict ISO base."""
        unresolved = parse_period('本年累计')
        self.assertEqual(unresolved['kind'], 'cumulative')
        self.assertIsNone(unresolved['start'])
        self.assertIsNone(unresolved['end'])
        self.assertTrue(unresolved['review_required'])

        resolved = parse_period('本年累计', base='2025-06-30')
        self.assertEqual(
            resolved,
            {
                'kind': 'cumulative',
                'start': '2025-01-01',
                'end': '2025-06-30',
                'review_required': False,
            },
        )
        invalid_base = parse_period('本年累计', base='2025-02-29')
        self.assertIsNone(invalid_base['start'])
        self.assertIsNone(invalid_base['end'])
        self.assertTrue(invalid_base['review_required'])
        self.assertIn('reason', invalid_base)

    def test_comparison_and_relative_labels_are_not_guessed(self):
        """Keep comparative periods unresolved even when a base is supplied."""
        for label in ('上年同期', '较年初', '环比', '同比', '前三季度'):
            with self.subTest(label=label):
                result = parse_period(label, base='2025-06-30')
                self.assertEqual(result['kind'], 'relative')
                self.assertIsNone(result['start'])
                self.assertIsNone(result['end'])
                self.assertTrue(result['review_required'])
                self.assertIn('reason', result)

    def test_impossible_dates_months_quarters_and_years_are_invalid(self):
        """Return invalid results for impossible calendar labels."""
        labels = (
            '0000年',
            '2025年13月',
            '2025年零月',
            '2025年2月29日',
            '截至2025年2月30日',
            '截至2025年13月末',
            '2025年5季度',
            '2025Q5',
            '截至2025-02-30',
        )
        for label in labels:
            with self.subTest(label=label):
                result = parse_period(label)
                self.assertEqual(result['kind'], 'invalid')
                self.assertIsNone(result['start'])
                self.assertIsNone(result['end'])
                self.assertTrue(result['review_required'])
                self.assertIn('reason', result)

    def test_reversed_month_and_quarter_ranges_are_invalid(self):
        """Reject date ranges whose start follows their end."""
        for label in ('2025年6—1月', '2025年12月至2025年2月', '2025年3—1季度'):
            with self.subTest(label=label):
                result = parse_period(label)
                self.assertEqual(result['kind'], 'invalid')
                self.assertIsNone(result['start'])
                self.assertIsNone(result['end'])
                self.assertTrue(result['review_required'])

    def test_nonperiod_text_non_strings_and_oversized_strings_return_none(self):
        """Ignore unrelated inputs and enforce the string length bound."""
        for value in ('', '营业收入', '截至本年', None, 2025, ['2025年6月']):
            with self.subTest(value=value):
                self.assertIsNone(parse_period(value))
        self.assertIsNone(parse_period('2025年' + (' ' * 125)))


if __name__ == '__main__':
    unittest.main()
