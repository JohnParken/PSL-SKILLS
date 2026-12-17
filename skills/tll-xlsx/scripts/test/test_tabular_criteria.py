#!/usr/bin/env python3
"""Tests for the bounded table-summary formula parser."""

import sys
import unittest
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# The explicit path setup is required for isolated execution with ``-I``.
# pylint: disable-next=wrong-import-position
from tabular_criteria import parse_dynamic, parse_summary, wildcard_match  # noqa: E402


class ParseSummaryTests(unittest.TestCase):
    """Verify supported summary formulas and safe rejection boundaries."""

    def test_subtotal_codes_and_absolute_cell_ranges(self):
        """Accept supported SUBTOTAL codes and absolute references."""
        self.assertEqual(
            parse_summary("=subtotal(9, $C$2:$C$8)"),
            {
                "function": "SUBTOTAL",
                "code": 9,
                "sum_range": ("C", 2, 8),
                "criteria": [],
            },
        )
        self.assertEqual(
            parse_summary("SUBTOTAL(109,$XFD$1048576)"),
            {
                "function": "SUBTOTAL",
                "code": 109,
                "sum_range": ("XFD", 1048576, 1048576),
                "criteria": [],
            },
        )

    def test_sumif_defaults_sum_range_and_preserves_coordinates(self):
        """Default SUMIF's sum range and preserve explicit coordinates."""
        self.assertEqual(
            parse_summary('SUMIF(b2:B8,">=1.25")'),
            {
                "function": "SUMIF",
                "code": None,
                "sum_range": ("B", 2, 8),
                "criteria": [(('B', 2, 8), ">=", Decimal("1.25"))],
            },
        )
        self.assertEqual(
            parse_summary('=SUMIF(A2:A7,"item",$C$3:$C$9)'),
            {
                "function": "SUMIF",
                "code": None,
                "sum_range": ("C", 3, 9),
                "criteria": [(('A', 2, 7), "=", "item")],
            },
        )

    def test_sumifs_supports_eight_pairs_and_retains_each_range(self):
        """Accept at most eight pairs and keep their independent ranges."""
        arguments = ["$Z$20:$Z$30"]
        expected_criteria = []
        for index in range(8):
            column = chr(ord("A") + index)
            first = index + 1
            last = first + 4
            arguments.extend([f"{column}{first}:{column}{last}", f'"v{index}"'])
            expected_criteria.append(((column, first, last), "=", f"v{index}"))

        result = parse_summary("SUMIFS(" + ",".join(arguments) + ")")
        self.assertEqual(result["function"], "SUMIFS")
        self.assertEqual(result["sum_range"], ("Z", 20, 30))
        self.assertEqual(result["criteria"], expected_criteria)
        self.assertIsNone(
            parse_summary("SUMIFS(" + ",".join(arguments + ["A1", "1"]) + ")")
        )

    def test_numeric_and_text_criteria_operators(self):
        """Parse simple numbers, operators, commas, and doubled quotes."""
        cases = (
            ("2", "=", Decimal(2)),
            ('"2.500"', "=", Decimal("2.500")),
            ('"<>-3"', "<>", Decimal("-3")),
            ('"<.5"', "<", Decimal(".5")),
            ('">=text"', ">=", "text"),
            ('"a,b"', "=", "a,b"),
            ('"say ""hi"""', "=", 'say "hi"'),
        )
        for criterion, operator, operand in cases:
            with self.subTest(criterion=criterion):
                result = parse_summary(f"SUMIF(A1:A2,{criterion})")
                self.assertEqual(
                    result["criteria"], [(('A', 1, 2), operator, operand)]
                )

    def test_literal_and_numeric_size_limits(self):
        """Enforce the configured bounds for text and numeric literals."""
        self.assertIsNotNone(parse_summary('SUMIF(A1,"' + "x" * 128 + '")'))
        self.assertIsNone(parse_summary('SUMIF(A1,"' + "x" * 129 + '")'))
        self.assertIsNotNone(parse_summary("SUMIF(A1," + "9" * 100 + ")"))
        self.assertIsNone(parse_summary("SUMIF(A1," + "9" * 101 + ")"))

    def test_unsupported_formula_shapes_are_rejected(self):
        """Reject computed, wildcard, cross-sheet, and unsupported calls."""
        formulas = (
            "COUNTIF(A1:A2,1)",
            "SUMIF(A1:A2)",
            'SUMIF(A1:A2,"")',
            'SUMIF(A1:A2,">")',
            "SUMIF(A1:A2,A1)",
            "SUMIF(A1:A2,1+2)",
            'SUMIF(A1:A2,"x"&"y")',
            'SUMIF(A1:B2,"x")',
            'SUMIF(Sheet1!A1:A2,"x")',
            'SUMIF([Book.xlsx]Sheet1!A1:A2,"x")',
            'SUMIF(A1:A2,IF(TRUE,"x","y"))',
            'SUMIF(A1:A2,"a*")',
            'SUMIF(A1:A2,"a?")',
            'SUMIF(A1:A2,"a~*")',
            'SUMIF(A1:A2,"1e5")',
            "SUMIF(A1:A2,1e5)",
            "SUMIF(A1:A2,TRUE)",
            "SUBTOTAL(1,A1:A2)",
            "SUBTOTAL(9,A1:B2)",
            "SUBTOTAL(9.0,A1:A2)",
        )
        for formula in formulas:
            with self.subTest(formula=formula):
                self.assertIsNone(parse_summary(formula))

    def test_invalid_or_out_of_grid_ranges_are_rejected(self):
        """Reject invalid A1 references and ranges outside Excel's grid."""
        formulas = (
            'SUMIF(A0,"x")',
            'SUMIF(A1048577,"x")',
            'SUMIF(XFE1,"x")',
            'SUMIF(ZZZ1,"x")',
            'SUMIF(A01,"x")',
            'SUMIF(A1:B1,"x")',
            'SUMIF(A1:A2:C3,"x")',
            'SUMIF(A١,"x")',
        )
        for formula in formulas:
            with self.subTest(formula=formula):
                self.assertIsNone(parse_summary(formula))

    def test_malformed_and_oversized_inputs_are_rejected(self):
        """Reject malformed syntax and inputs beyond the parser budget."""
        self.assertIsNone(parse_summary(None))
        self.assertIsNone(parse_summary(""))
        self.assertIsNone(parse_summary("=SUMIF(A1:A2,\"x\""))
        self.assertIsNone(parse_summary('SUMIF(A1:A2,"unterminated)'))
        self.assertIsNone(parse_summary("SUMIF(A1:A2,1) trailing"))
        self.assertIsNone(parse_summary("SUMIF(A1:A2,1)" + " " * 8192))
        self.assertIsNone(parse_summary('SUMIF(A1,"' + "9" * 101 + '")'))


class ParseDynamicTests(unittest.TestCase):
    """Verify bounded cell resolution, date serials, and wildcard matching."""

    def test_literal_grammar_matches_summary_results(self):
        """Keep the existing literal formula grammar and output shape."""
        formula = 'SUMIFS(C1:C4,A1:A4,">=2",B1:B4,"item*")'
        result = parse_dynamic(formula, lambda _sheet, _reference: None, "1900")
        self.assertEqual(
            result,
            {
                "function": "SUMIFS",
                "code": None,
                "sum_range": ("C", 1, 4),
                "criteria": [
                    (("A", 1, 4), ">=", Decimal("2")),
                    (("B", 1, 4), "=", "item*"),
                ],
            },
        )

    def test_resolves_relative_absolute_and_internal_sheet_references(self):
        """Resolve only normalized cells, retaining internal sheet names."""
        values = {
            (None, "B2"): Decimal("5.5"),
            ("Sales Data", "C3"): "north*",
            ("数据", "D4"): "Q?",
            ("R&D, Q1", "E5"): "a~*b",
        }

        def resolve(sheet, reference):
            return values.get((sheet, reference))

        for mixed in ("$B2", "B$2"):
            result = parse_dynamic(f"SUMIF(A1:A2,{mixed})", resolve, "1900")
            self.assertEqual(result["criteria"], [(("A", 1, 2), "=", Decimal("5.5"))])
        expected_criteria = (
            (("A", 1, 2), "=", Decimal("5.5")),
            (("A", 1, 2), "=", "north*"),
            (("A", 1, 2), "=", "Q?"),
            (("A", 1, 2), "=", "a~*b"),
        )
        formulas = (
            "SUMIF(A1:A2,$B$2)",
            "SUMIF(A1:A2,'Sales Data'!$C$3)",
            "SUMIF(A1:A2,数据!D4)",
            "SUMIF(A1:A2,'R&D, Q1'!$E$5)",
        )
        results = [parse_dynamic(formula, resolve, "1900") for formula in formulas]
        self.assertEqual(
            tuple(result["criteria"][0] for result in results), expected_criteria
        )

    def test_comparison_concatenation_resolves_numeric_and_text_values(self):
        """Accept one comparison operator concatenated with a criterion cell."""
        values = {(None, "B1"): 10, (None, "C1"): "blue?"}

        def resolve(sheet, reference):
            return values.get((sheet, reference))

        numeric = parse_dynamic('SUMIF(A1:A2,">="&B1)', resolve, "1900")
        text = parse_dynamic('SUMIF(A1:A2,"<>"&C1)', resolve, "1900")
        self.assertEqual(
            numeric["criteria"], [(("A", 1, 2), ">=", Decimal(10))]
        )
        self.assertEqual(text["criteria"], [(("A", 1, 2), "<>", "blue?")])

    def test_date_criteria_use_the_requested_excel_epoch(self):
        """Map supported calendar dates to the selected Excel serial system."""

        def resolver(_sheet, _reference):
            return None

        date_1900 = parse_dynamic("SUMIF(A1:A2,DATE(1900,3,1))", resolver, "1900")
        date_1904 = parse_dynamic("SUMIF(A1:A2,DATE(1904,1,1))", resolver, "1904")
        concatenated = parse_dynamic(
            'SUMIF(A1:A2,">="&DATE(1900,3,1))', resolver, "1900"
        )
        self.assertEqual(date_1900["criteria"], [(("A", 1, 2), "=", Decimal(61))])
        self.assertEqual(date_1904["criteria"], [(("A", 1, 2), "=", Decimal(0))])
        self.assertEqual(
            concatenated["criteria"], [(("A", 1, 2), ">=", Decimal(61))]
        )

    def test_wildcard_match_is_case_insensitive_full_text_and_escape_aware(self):
        """Match star, question, and escaped wildcard characters safely."""
        cases = (
            ("Northern", "north*", True),
            ("Q7", "q?", True),
            ("a*b", "a~*b", True),
            ("a?b", "a~?b", True),
            ("a~b", "a~~b", True),
            ("northbound", "north", False),
        )
        for value, pattern, expected in cases:
            with self.subTest(value=value, pattern=pattern):
                self.assertIs(wildcard_match(value, pattern), expected)

    def test_wildcard_match_rejects_ambiguous_or_oversized_inputs(self):
        """Keep wildcard matching bounded and reject malformed escapes."""
        self.assertIsNone(wildcard_match("text", "tail~"))
        self.assertIsNone(wildcard_match("text", "~x"))
        self.assertIsNone(wildcard_match("x" * 4097, "*"))
        self.assertIsNone(wildcard_match("text", "x" * 129))
        self.assertIsNone(wildcard_match(1, "*"))

    def test_dynamic_parser_fails_closed_on_unsupported_references_and_values(self):
        """Reject external, computed, out-of-grid, and invalid resolver input."""
        calls = []

        def resolve(sheet, reference):
            calls.append((sheet, reference))
            return True

        formulas = (
            'SUMIF(A1:A2,"x",OFFSET(A1,0,0,2,1))',
            "SUMIF(A1:A2,B1+1)",
            'SUMIF(A1:A2,"*"&B1)',
            "SUMIF(A1:A2,[Book.xlsx]Sheet1!B1)",
            "SUMIF(A1:A2,Sheet1!XFE1)",
            "SUMIF(A1:A2,$B$$1)",
            'SUMIF(A1:A2,"x~")',
            "SUMIF(A1:A2,DATE(2024,13,1))",
            "SUMIF(A1:A2,DATE(1900,2,29))",
        )
        for formula in formulas:
            with self.subTest(formula=formula):
                self.assertIsNone(parse_dynamic(formula, resolve, "1900"))
        self.assertEqual(calls, [])
        self.assertIsNone(parse_dynamic("SUMIF(A1:A2,B1)", resolve, "1901"))
        self.assertIsNone(parse_dynamic("SUMIF(A1:A2,B1)", None, "1900"))

    def test_dynamic_parser_rejects_unavailable_and_oversized_values(self):
        """Reject absent, unsupported, and out-of-budget resolver values."""
        values = {
            "A1": None,
            "A2": "x" * 129,
            "A3": Decimal("1E101"),
            "A4": Decimal("NaN"),
        }
        for reference in values:
            with self.subTest(reference=reference):
                self.assertIsNone(
                    parse_dynamic(
                        f"SUMIF(B1:B2,{reference})",
                        lambda _sheet, cell: values[cell],
                        "1900",
                    )
                )

if __name__ == "__main__":
    unittest.main()
