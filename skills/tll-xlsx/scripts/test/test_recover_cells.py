# SPDX-License-Identifier: MIT
"""Exercise bounded worksheet cell recovery and local refusal behavior."""

from decimal import Decimal
from xml.etree import ElementTree as ET
import sys
from pathlib import Path
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from xlsx_recover_cells import NS, recover_cells


def worksheet():
    root = ET.Element(NS + "worksheet")
    return root, ET.SubElement(root, NS + "sheetData")


def row(sheet_data, number):
    return ET.SubElement(sheet_data, NS + "row", {"r": str(number)})


def cell(row_node, ref=None, *, kind=None, style=None, value=None, formula=None,
         formula_attributes=None, inline=None):
    attributes = {}
    if ref is not None:
        attributes["r"] = ref
    if kind is not None:
        attributes["t"] = kind
    if style is not None:
        attributes["s"] = style
    result = ET.SubElement(row_node, NS + "c", attributes)
    if formula is not None:
        formula_node = ET.SubElement(result, NS + "f", formula_attributes or {})
        formula_node.text = formula
    if value is not None:
        value_node = ET.SubElement(result, NS + "v")
        value_node.text = value
    if inline is not None:
        inline_node = ET.SubElement(result, NS + "is")
        text_node = ET.SubElement(inline_node, NS + "t")
        text_node.text = inline
    return result


class RecoverCellsTests(unittest.TestCase):
    def test_recover_mixed_text_and_lexical_booleans(self):
        """Retain order, exclude pronunciation and reject ambiguous booleans."""
        root, sheet_data = worksheet()
        first = row(sheet_data, 1)
        first.append(ET.fromstring(f'<c xmlns="{NS[1:-1]}" r="A1" t="inlineStr"><is><r><t>重</t></r><t>庆</t><rPh><t>cq</t></rPh></is></c>'))
        cell(first, "B1", kind="b", value=" true ")
        cell(first, "C1", kind="b", value="false")
        cell(first, "D1", kind="b", value="yes")
        cells, gaps, warnings = recover_cells(root, [], (1, 1, 1, 4))
        self.assertEqual(cells['A1']['value'], '重庆')
        self.assertIs(cells['B1']['value'], True)
        self.assertIs(cells['C1']['value'], False)
        self.assertIn('D1', gaps)
        self.assertEqual(warnings['invalid_boolean_value'], 1)

    def test_parser_shape_and_rectangle_filter(self):
        root, sheet_data = worksheet()
        first_row = row(sheet_data, 1)
        cell(first_row, "A1", kind="s", value="0")
        cell(first_row, "B1", kind="n", style="7", value="2.50", formula="A0",
             formula_attributes={"t": "shared", "si": "3"})
        cell(first_row, "C1", kind="inlineStr", inline="inside")
        cell(first_row, "D1", kind="b", value="1")
        cell(first_row, "E1", kind="e", value="#N/A")
        cell(first_row, "F1", kind="str", value="cached text")
        cell(first_row, "G1", kind="d", value="2026-12-16")
        cell(first_row, "H1", kind="n", value="invalid")
        cells, gaps, warnings = recover_cells(root, ["shared value"], (1, 1, 1, 8))

        self.assertEqual(set(cells), {"A1", "B1", "C1", "D1", "E1", "F1", "G1"})
        self.assertEqual(cells["A1"], {
            "value": "shared value", "type": "s", "style": "0", "formula": None,
            "formula_attributes": {}, "cache_status": "not_applicable",
        })
        self.assertEqual(cells["B1"], {
            "value": Decimal("2.50"), "type": "n", "style": "7", "formula": "A0",
            "formula_attributes": {"t": "shared", "si": "3"},
            "cache_status": "unverified",
        })
        self.assertEqual(cells["C1"]["value"], "inside")
        self.assertIs(cells["D1"]["value"], True)
        self.assertEqual(cells["E1"]["value"], "#N/A")
        self.assertEqual(cells["G1"]["value"], "2026-12-16")
        self.assertEqual(gaps, {"H1": "Invalid numeric value"})
        self.assertEqual(warnings, {"invalid_numeric_value": 1})

    def test_row_index_conflict_marks_both_addresses(self):
        root, sheet_data = worksheet()
        row_node = row(sheet_data, 2)
        cell(row_node, "A3", value="10")
        cell(row_node, "B2", value="20")
        cells, gaps, warnings = recover_cells(root, [], (2, 1, 3, 2))

        self.assertEqual(set(cells), {"B2"})
        self.assertEqual(set(gaps), {"A2", "A3"})
        self.assertEqual(set(gaps.values()), {"Row index conflicts with cell address"})
        self.assertEqual(warnings, {"row_cell_address_conflict": 1})

    def test_only_uniquely_bracketed_missing_coordinates_are_recovered(self):
        root, sheet_data = worksheet()
        first_row = row(sheet_data, 1)
        cell(first_row, "A1", kind="str", value="left")
        cell(first_row, kind="str", value="middle")
        cell(first_row, "C1", kind="str", value="right")
        second_row = row(sheet_data, 2)
        cell(second_row, "A2", kind="str", value="left")
        cell(second_row, kind="str", value="middle one")
        cell(second_row, kind="str", value="middle two")
        cell(second_row, "D2", kind="str", value="right")
        cells, gaps, warnings = recover_cells(root, [], (1, 1, 2, 4))

        self.assertEqual(set(cells), {"A1", "B1", "C1", "A2", "B2", "C2", "D2"})
        self.assertEqual(cells["B1"]["value"], "middle")
        self.assertEqual(cells["B2"]["value"], "middle one")
        self.assertEqual(cells["C2"]["value"], "middle two")
        self.assertEqual(gaps, {})
        self.assertEqual(warnings, {"recovered_cell_coordinate": 3})

    def test_ambiguous_nonblank_coordinate_refuses_the_projection(self):
        root, sheet_data = worksheet()
        row_node = row(sheet_data, 1)
        cell(row_node, "A1", kind="str", value="left")
        cell(row_node, value="unknown")
        cell(row_node, "D1", kind="str", value="right")

        with self.assertRaisesRegex(ValueError, "without a unique address"):
            recover_cells(root, [], (1, 1, 1, 4))

    def test_equivalent_duplicates_collapse_and_conflicts_become_gaps(self):
        root, sheet_data = worksheet()
        row_node = row(sheet_data, 1)
        cell(row_node, "A1", value="10")
        cell(row_node, "A1", value="10.0")
        cell(row_node, "B1", value="20")
        cell(row_node, "B1", value="21")
        cell(row_node, "B1", value="20")
        cell(row_node, "C1", value="30")
        cells, gaps, warnings = recover_cells(root, [], (1, 1, 1, 3))

        self.assertEqual(set(cells), {"A1", "C1"})
        self.assertEqual(cells["A1"]["value"], Decimal("10"))
        self.assertEqual(gaps, {"B1": "Conflicting duplicate cell values"})
        self.assertEqual(warnings, {
            "equivalent_duplicate_cell": 1,
            "conflicting_duplicate_cell": 1,
        })

    def test_bad_values_are_local_and_error_or_missing_cache_cells_survive(self):
        root, sheet_data = worksheet()
        row_node = row(sheet_data, 1)
        cell(row_node, "A1", kind="s", value="2")
        cell(row_node, "B1", kind="n", value="not a number")
        cell(row_node, "C1", kind="b", value="2")
        cell(row_node, "D1", kind="custom", value="bad")
        cell(row_node, "E1", kind="e", value="#DIV/0!")
        cell(row_node, "F1", formula="A1+1")
        cell(row_node, "G1", kind="str", formula="A1", value="")
        cell(row_node, "H1", kind="s")
        cell(row_node, "I1", kind="b")
        cells, gaps, warnings = recover_cells(root, ["only one string"], (1, 1, 1, 9))

        self.assertEqual(set(cells), {"E1", "F1", "G1"})
        self.assertEqual(cells["E1"]["value"], "#DIV/0!")
        self.assertEqual(cells["F1"]["value"], None)
        self.assertEqual(cells["F1"]["cache_status"], "missing")
        self.assertEqual(cells["G1"]["value"], "")
        self.assertEqual(cells["G1"]["cache_status"], "unverified")
        self.assertEqual(set(gaps), {"A1", "B1", "C1", "D1", "H1", "I1"})
        self.assertEqual(warnings, {
            "invalid_shared_string_index": 1,
            "invalid_numeric_value": 1,
            "invalid_boolean_value": 1,
            "unknown_cell_type": 1,
            "missing_shared_string_index": 1,
            "missing_boolean_value": 1,
        })

    def test_invalid_row_index_never_returns_its_values(self):
        root, sheet_data = worksheet()
        row_node = ET.SubElement(sheet_data, NS + "row", {"r": "0"})
        cell(row_node, "A1", value="possibly misplaced")
        cell(row_node, "B1", kind="n")
        cells, gaps, warnings = recover_cells(root, [], (1, 1, 1, 2))

        self.assertEqual(cells, {})
        self.assertEqual(gaps, {"A1": "Invalid row index", "B1": "Invalid row index"})
        self.assertEqual(warnings, {"invalid_row_index": 1})

    def test_only_target_content_counts_toward_the_position_limit(self):
        root, sheet_data = worksheet()
        row_node = row(sheet_data, 1)
        cell(row_node, "A1", value="1")
        cell(row_node, "B1", kind="n", style="4")
        cell(row_node, "C1", kind="n", style="5")
        cell(row_node, "D1", value="outside")
        with patch("xlsx_recover_cells.MAX_CELLS", 1):
            cells, gaps, warnings = recover_cells(root, [], (1, 1, 1, 3))

        self.assertEqual(set(cells), {"A1", "B1", "C1"})
        self.assertIsNone(cells["B1"]["value"])
        self.assertIsNone(cells["C1"]["value"])
        self.assertEqual((gaps, warnings), ({}, {}))

    def test_rectangle_is_sparse_even_when_it_covers_the_whole_sheet(self):
        root, _ = worksheet()

        cells, gaps, warnings = recover_cells(root, [], (1, 1, 1048576, 16384))

        self.assertEqual((cells, gaps, warnings), ({}, {}, {}))


if __name__ == "__main__":
    unittest.main()
