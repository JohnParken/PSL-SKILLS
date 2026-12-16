# SPDX-License-Identifier: MIT
"""Regression tests for ambiguous OOXML cell row attribution."""
from decimal import Decimal
from importlib import import_module
from pathlib import Path
import sys
import unittest

TESTS = Path(__file__).resolve().parent
SCRIPTS = TESTS.parent
sys.path.insert(0, str(TESTS))
sys.path.insert(0, str(SCRIPTS))

fixture = import_module('test_wps_ooxml_sheet')
T = fixture.T
package = fixture.package
check_selection = import_module('et_value_integrity').check_selection
read_bytes = import_module('read_et').read_bytes


def worksheet(rows):
    """Build a worksheet with independently supplied row and cell references."""
    return f'<worksheet xmlns="{T}"><sheetData>{rows}</sheetData></worksheet>'


def read_rows(rows):
    """Read a synthetic worksheet through the public byte parser."""
    data = package(overrides={
        'xl/worksheets/sheet1.xml': worksheet(rows),
    })
    return read_bytes(data)


class RowConflictTests(unittest.TestCase):
    """A row mismatch invalidates both plausible coordinates without inventing data."""

    def test_mismatch_blocks_declared_and_row_implied_cells_only(self):
        """Block the two candidate cells while leaving independent cells usable."""
        result = read_rows(
            '<row r="1"><c r="A1"><v>1</v></c></row>'
            '<row r="2"><c r="A2"><v>20</v></c><c r="B3"><v>30</v></c></row>'
            '<row r="4"><c r="A4"><v>40</v></c></row>')
        sheet = result['sheets'][0]
        cells = sheet['cells']

        self.assertEqual(cells['B3']['value'], Decimal(30))
        self.assertNotIn('B2', cells)
        self.assertIn('cell_row_mismatch', {item['code'] for item in result['issues']})

        implied = check_selection(result, sheet, (2, 2, 2, 2))
        declared = check_selection(result, sheet, (3, 2, 3, 2))
        self.assertEqual(implied['status'], 'unverified')
        self.assertEqual(declared['status'], 'unverified')
        self.assertEqual(implied['affected_cell_examples'], ['B2'])
        self.assertEqual(declared['affected_cell_examples'], ['B3'])

        for row, value in ((2, Decimal(20)), (4, Decimal(40))):
            ref = f'A{row}'
            self.assertEqual(cells[ref]['value'], value)
            checked = check_selection(result, sheet, (row, 1, row, 1))
            self.assertEqual(checked['status'], 'complete')

    def test_implicit_reference_stops_after_conflict_and_resumes_at_explicit_anchor(self):
        """Skip an unlocated value after a conflict, then resume from a valid anchor."""
        result = read_rows(
            '<row r="2"><c r="B3"><v>30</v></c><c><v>99</v></c>'
            '<c r="D2"><v>40</v></c><c><v>50</v></c></row>')
        cells = result['sheets'][0]['cells']

        self.assertEqual(cells['B3']['value'], Decimal(30))
        self.assertNotIn('C2', cells)
        self.assertEqual(cells['D2']['value'], Decimal(40))
        self.assertEqual(cells['E2']['value'], Decimal(50))
        self.assertIn('cell_reference_not_inferred',
                      {item['code'] for item in result['issues']})
        checked = check_selection(result, result['sheets'][0], (2, 3, 2, 3))
        self.assertEqual(checked['status'], 'unverified')

    def test_implicit_reference_stops_after_malformed_reference(self):
        """Skip implicit cells after an invalid coordinate and fail closed."""
        result = read_rows(
            '<row r="2"><c r="A2"><v>20</v></c><c r="?B2"><v>30</v></c>'
            '<c><v>99</v></c><c r="D2"><v>40</v></c><c><v>50</v></c></row>')
        cells = result['sheets'][0]['cells']

        self.assertEqual(cells['A2']['value'], Decimal(20))
        self.assertNotIn('B2', cells)
        self.assertNotIn('C2', cells)
        self.assertEqual(cells['D2']['value'], Decimal(40))
        self.assertEqual(cells['E2']['value'], Decimal(50))
        self.assertIn('cell_reference_not_interpreted',
                      {item['code'] for item in result['issues']})
        self.assertIn('cell_reference_not_inferred',
                      {item['code'] for item in result['issues']})
        checked = check_selection(result, result['sheets'][0], (2, 1, 2, 1))
        self.assertEqual(checked['status'], 'unverified')

    def test_ordinary_implicit_reference_inference_is_unchanged(self):
        """Retain normal consecutive reference inference for a clean row."""
        result = read_rows(
            '<row r="2"><c><v>10</v></c><c><v>20</v></c></row>')
        cells = result['sheets'][0]['cells']

        self.assertEqual(cells['A2']['value'], Decimal(10))
        self.assertEqual(cells['B2']['value'], Decimal(20))
        self.assertIn('cell_reference_inferred',
                      {item['code'] for item in result['issues']})


if __name__ == '__main__':
    unittest.main()
