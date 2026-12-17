# SPDX-License-Identifier: MIT
"""Exercise bounded literal SUM reference coverage checks."""
import unittest
from pathlib import Path
import sys


# The repository runner starts this suite with isolated imports.
SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

# pylint: disable=wrong-import-position
from tabular_sumrefs import check_sum, formula_group, resolve_groups
# pylint: enable=wrong-import-position


class SumReferenceTests(unittest.TestCase):
    """Check exact interval coverage and unsupported formula boundaries."""

    def test_shared_formulas_require_unique_anchor_and_supported_expression(self):
        """Neither duplicate masters nor unsupported references can invent a formula."""
        def member(text='', span=None):
            attrs = dict(t='shared', si='2')
            if span:
                attrs['ref'] = span
            return dict(formula=dict(text=text, group=formula_group(attrs)))
        for expression, expected in [('SUM($A1:B$9)', 'SUM($A2:C$9)'), ('外表!A1', None), ('"A1"', None), ('XFD1', None)]:
            cells = {'B2': member(expression, 'B2:C3'), 'C3': member()}
            resolve_groups(cells)
            self.assertEqual(cells['C3']['formula']['group'].get('derived_text'), expected)
        cells = {'B2': member('A1', 'B2:C3'), 'B3': member('A2', 'B3:C3'), 'C3': member()}
        resolve_groups(cells)
        self.assertTrue(all(item['formula']['group']['status'] == 'unresolved' for item in cells.values()))

    def test_same_column_cells_and_ranges_match_across_expected_gaps(self):
        """Allow explicit expected gaps while matching all detail rows."""
        result = check_sum(
            " =sum( $A$2:$A$3 , A7, $A9:$A$10 ) ",
            "A",
            [(2, 3), (7, 7), (9, 10)],
        )

        self.assertEqual(result["status"], "matched")
        self.assertEqual(result["diagnostics"], {})

    def test_missing_row_reports_first_missing(self):
        """Report the first omitted row in a large expected interval."""
        result = check_sum("=SUM(A2:A4,A8:A9)", "A", [(2, 5), (8, 9)])

        self.assertEqual(result["status"], "mismatch")
        self.assertEqual(result["diagnostics"]["first_missing_row"], 5)

    def test_excluded_subtotal_inside_gap_is_excess(self):
        """Detect an excluded subtotal included by one broad formula range."""
        result = check_sum("=SUM(A2:A10)", "A", [(2, 3), (7, 10)])

        self.assertEqual(result["status"], "mismatch")
        self.assertEqual(result["diagnostics"]["first_excess_row"], 4)

    def test_overlapping_terms_report_duplicate_and_extra_coverage(self):
        """Find overlapping coverage without counting rows individually."""
        result = check_sum("=SUM(A1:A3,A3:A6)", "A", [(1, 6)])

        self.assertEqual(result["status"], "mismatch")
        self.assertEqual(result["diagnostics"]["first_duplicate_row"], 3)

    def test_incorrect_column_is_reported_with_missing_target_rows(self):
        """Identify a valid reference to a different worksheet column."""
        result = check_sum("=SUM(B1:B2)", "A", [(1, 2)])

        self.assertEqual(result["status"], "mismatch")
        self.assertEqual(result["diagnostics"]["first_wrong_column"]["column"], "B")
        self.assertEqual(result["diagnostics"]["first_missing_row"], 1)

    def test_unsupported_syntax_returns_unverified(self):
        """Decline formulas outside the supported literal SUM grammar."""
        formulas = (
            None,
            "=AVERAGE(A1:A2)",
            "=SUM(Sheet1!A1:A2)",
            "=SUM([other.xlsx]Sheet1!A1)",
            "=SUM(A1:B2)",
            "=SUM(A1048577)",
            "=SUM(XFE1)",
            "=SUM(A" + "9" * 5000 + ")",
        )
        for formula in formulas:
            with self.subTest(formula=formula):
                result = check_sum(formula, "A", [(1, 2)])
                self.assertEqual(result["status"], "unverified")

    def test_formula_and_term_limits_return_unverified(self):
        """Bound both formula text length and the number of SUM terms."""
        long_formula = "=SUM(" + "A1," * 2048 + "A1)"
        many_terms = "=SUM(" + ",".join(["A1"] * 257) + ")"

        self.assertEqual(check_sum(long_formula, "A", [(1, 1)])["status"],
                         "unverified")
        self.assertEqual(check_sum(many_terms, "A", [(1, 1)])["status"],
                         "unverified")

    def test_empty_expected_intervals_return_unverified(self):
        """Decline comparison when no expected detail rows are supplied."""
        result = check_sum("=SUM(A1)", "A", [])

        self.assertEqual(result["status"], "unverified")


if __name__ == "__main__":
    unittest.main()
