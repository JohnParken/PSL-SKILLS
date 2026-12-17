# SPDX-License-Identifier: MIT
"""Exercise bounded streaming projections of transitional OOXML worksheet rows."""

from decimal import Decimal
from io import BytesIO
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
# The test runner uses -I, so the Skill script directory must be added explicitly.
# pylint: disable=wrong-import-position
from tabular_sheet_rows import iter_rows, read_strings, scan_merges, scan_references


MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"


def worksheet(body, suffix=""):
    """Wrap worksheet fragments in the transitional SpreadsheetML namespace."""
    return (f'<worksheet xmlns="{MAIN}"><sheetData>{body}</sheetData>'
            f'{suffix}</worksheet>').encode()


class TabularSheetRowsTests(unittest.TestCase):
    """Check streamed values, structural rejection, and resource guards."""

    def parse(self, source, bounds=(1, 1, 10, 10), strings=None):
        """Parse one in-memory worksheet fixture to exhaustion."""
        return list(iter_rows(BytesIO(source), bounds, strings or []))

    def test_streams_physical_rows_and_typed_values_in_bounds(self):
        """Preserve physical rows and typed values while projecting columns."""
        source = worksheet(
            '<row r="1">'
            '<c r="A1" t="s"><v>0</v></c>'
            '<c r="B1"><v>123.45</v></c>'
            '<c r="C1" t="b"><v>1</v></c>'
            '<c r="D1" t="d"><v>2026-12-16T10:11:12Z</v></c>'
            '<c r="E1"><f>1+1</f><v>2</v></c>'
            '<c r="F1" t="inlineStr"><is><r><rPr><b/></rPr><t>Hi</t></r>'
            '<rPh sb="0" eb="1"><t>phonetic</t></rPh><r><t>!</t></r></is></c>'
            '</row><row r="2"/><row r="3"><c r="C3"><v>9</v></c></row>'
        )
        rows = self.parse(source, (1, 2, 3, 3), ["A&B"])
        self.assertEqual([row[0] for row in rows], [1, 2, 3])
        self.assertEqual(rows[0][1], {
            2: (Decimal("123.45"), None, False),
            3: (True, None, False),
        })
        self.assertEqual(rows[1][1], {})
        self.assertEqual(rows[2][1], {3: (Decimal(9), None, False)})

    def test_rich_inline_and_shared_strings_exclude_phonetics(self):
        """Concatenate rich-text runs while excluding phonetic runs."""
        shared_xml = (
            f'<sst xmlns="{MAIN}"><si><t>A&amp;B</t></si>'
            '<si><r><rPr><b/></rPr><t>rich</t></r>'
            '<rPh sb="0" eb="1"><t>sound</t></rPh></si>'
            '<si><unsupported/></si></sst>'
        ).encode()
        strings = read_strings(BytesIO(shared_xml))
        self.assertEqual(strings, ["A&B", "rich", None])
        source = worksheet(
            '<row r="1"><c r="A1" t="s"><v>1</v></c>'
            '<c r="B1" t="s"><v>2</v></c>'
            '<c r="C1" t="inlineStr"><is><t>one</t><rPh><t>two</t></rPh>'
            '<r><t>three</t></r></is></c></row>'
        )
        values = self.parse(source, strings=strings)[0][1]
        self.assertEqual(values[1], ("rich", None, False))
        self.assertEqual(values[2], (None, "invalid_shared_string", False))
        self.assertEqual(values[3], ("onethree", None, False))
        sparse_xml = (
            f'<sst xmlns="{MAIN}"><si><t>unused</t></si>'
            '<si><r><rPr><b/></rPr><t>rich</t></r>'
            '<rPh sb="0" eb="1"><t>sound</t></rPh></si>'
            '<si><unsupported/></si><si><t>also unused</t></si></sst>'
        ).encode()
        sparse = read_strings(BytesIO(sparse_xml), wanted={1, 2, 9})
        self.assertEqual(sparse, {1: "rich"})
        sparse_source = worksheet(
            '<row r="1"><c r="A1" t="s"><v>1</v></c>'
            '<c r="B1" t="s"><v>2</v></c></row>'
        )
        sparse_values = self.parse(sparse_source, (1, 1, 1, 2), sparse)[0][1]
        self.assertEqual(sparse_values[1], ("rich", None, False))
        self.assertEqual(sparse_values[2], (None, "invalid_shared_string", False))

        total_xml = f'<sst xmlns="{MAIN}"><si><t>abc</t></si>' \
            '<si><t>def</t></si></sst>'.encode()
        with patch("tabular_sheet_rows.MAX_SHARED_TEXT", 5):
            with self.assertRaises(ValueError):
                read_strings(BytesIO(total_xml), wanted={1})
        trailing_damage = f'<sst xmlns="{MAIN}"><si><t>ok</t></si>' \
            '<si><t>unused</t></si><broken>'.encode()
        with self.assertRaises(ValueError):
            read_strings(BytesIO(trailing_damage), wanted={0})

        source = worksheet('<row r="1"><c r="A1" t="s"><v>0</v></c></row>')
        for strings in (
                {True: "bad"}, {-1: "bad"}, {1_048_576: "bad"}, {0: None}, {0: 4}):
            with self.subTest(strings=strings), self.assertRaises(ValueError):
                list(iter_rows(BytesIO(source), (1, 1, 1, 1), strings))
        for wanted in ([0], {True}, {-1}, {1_048_576}):
            with self.subTest(wanted=wanted), self.assertRaises(ValueError):
                read_strings(BytesIO(f'<sst xmlns="{MAIN}"/>'.encode()), wanted=wanted)

    def test_scan_references_collects_only_selected_valid_indices(self):
        """Reuse projected implicit columns and deduplicate selected references."""
        source = worksheet(
            '<row r="1"><c t="s"><v>2</v></c>'
            '<c r="B1" t="s"><v>2</v></c>'
            '<c t="s"><v>1</v></c><c r="D1" t="s"><v>4</v></c>'
            '<c r="E1" t="s"><v>1048576</v></c></row>',
            '<mergeCells><mergeCell ref="A1:C2"/>'
            '<mergeCell ref="G5:H6"/></mergeCells>',
        )
        bounds = (1, 1, 1, 3)
        merges, wanted = scan_references(BytesIO(source), bounds)
        self.assertEqual(merges, scan_merges(BytesIO(source), bounds))
        self.assertEqual(merges, [(1, 1, 2, 3)])
        self.assertEqual(wanted, {1, 2})
        out_of_bounds = worksheet(
            '<row r="1"><c r="A1" t="s"><v>1048576</v></c>'
            '<c r="B1" t="s"><v>12345678</v></c>'
            '<c r="C1" t="s"><v>2</v></c></row>'
        )
        self.assertEqual(scan_references(BytesIO(out_of_bounds), (1, 1, 1, 2)), ([], set()))
        truncated = b'<worksheet xmlns="' + MAIN.encode() + b'"><sheetData>' \
            b'<row r="1"><c r="A1" t="s"><v>0</v></c></row><broken>'
        with self.assertRaises(ValueError):
            scan_references(BytesIO(truncated), (1, 1, 1, 1))

    def test_reports_invalid_values_and_missing_formula_cache(self):
        """Expose unusable values with explicit reasons instead of counting them."""
        source = worksheet(
            '<row r="1"><c r="A1"><v>NaN</v></c>'
            '<c r="B1" t="e"><v>#DIV/0!</v></c>'
            '<c r="C1" t="d"><v>2026-02-30</v></c>'
            '<c r="D1"><f>1+2</f></c>'
            '<c r="E1" t="s"><v>5</v></c>'
            '<c r="F1" t="mystery"><v>4</v></c></row>'
        )
        values = self.parse(source)[0][1]
        self.assertEqual(values, {
            1: (None, "invalid_number", False),
            2: (None, "cell_error", False),
            3: (None, "invalid_date", False),
            4: (None, "missing_formula_cache", True),
            5: (None, "invalid_shared_string", False),
            6: (None, "unsupported_cell_type", False),
        })

    def test_foreign_extension_cannot_supply_rows(self):
        """Only the primary worksheet data contributes cells."""
        suffix = '<extLst><ext uri="extra"><x:row xmlns:x="urn:example" r="2"/></ext></extLst>'
        self.assertEqual(self.parse(worksheet('<row r="1"/>', suffix)), [(1, {})])
        with self.assertRaises(ValueError):
            self.parse(worksheet('<x:row xmlns:x="urn:example" r="2"/>'))

    def test_bad_scalar_lexemes_are_isolated(self):
        """Do not reinterpret damaged numeric tokens or empty caches as valid amounts."""
        source = worksheet(
            '<row r="1"><c r="A1"><v>1_2</v></c><c r="B1"><f>1+1</f><v/></c>'
            '<c r="C1" t="s"><v>' + '9' * 5000 + '</v></c><c r="D1"><v>1.25E+1</v></c></row>'
        )
        values = self.parse(source)[0][1]
        self.assertEqual(values[1], (None, "invalid_number", False))
        self.assertEqual(values[2], (None, "missing_formula_cache", True))
        self.assertEqual(values[3], (None, "invalid_shared_string", False))
        self.assertEqual(values[4], (Decimal("12.5"), None, False))

    def test_cached_formula_keeps_formula_flag_and_type(self):
        """Return the saved formula cache and retain its formula marker."""
        source = worksheet('<row r="1"><c r="A1" t="str"><f>"ok"</f><v>ok</v></c></row>')
        self.assertEqual(self.parse(source)[0][1], {1: ("ok", None, True)})

    def test_rejects_missing_or_invalid_bounds(self):
        """Reject malformed or out-of-range inclusive bounds."""
        source = worksheet('<row r="1"/>')
        for bounds in (None, (1, 1, 0, 1), (1, 1, 2, 16_385), (True, 1, 2, 2)):
            with self.subTest(bounds=bounds), self.assertRaises(ValueError):
                list(iter_rows(BytesIO(source), bounds, []))

    def test_rejects_ambiguous_rows_duplicate_cells_and_conflicting_rows(self):
        """Reject row and cell coordinates that cannot be projected safely."""
        invalid = (
            worksheet('<row r="1"/><row r="1"/>'),
            worksheet('<row r="1"><c r="A1"/><c r="A1"/></row>'),
            worksheet('<row r="1"><c/><c r="C1"/></row>'),
            worksheet('<row r="1"><c r="A2"/></row>'),
            worksheet('<row><c r="A1"/></row>'),
            worksheet('<row r="2"/><row r="1"/>'),
        )
        for source in invalid:
            with self.subTest(source=source), self.assertRaises(ValueError):
                self.parse(source)

    def test_parses_to_eof_and_catches_late_xml_failure(self):
        """Continue parsing after a selected row so late faults invalidate it."""
        class ChunkedStream:
            """Return one valid selected row before a malformed later chunk."""

            def __init__(self):
                """Set the two chunks returned by this test stream."""
                self.parts = iter((
                    f'<worksheet xmlns="{MAIN}"><sheetData><row r="1">'
                    '<c r="A1"><v>1</v></c></row>'.encode(),
                    b'<row r="2"><c r="A2"><v>2</v></c></row><broken>'
                    b'</sheetData></worksheet>',
                    b"",
                ))

            def read(self, _size):
                """Return the next test chunk, ignoring the requested size."""
                return next(self.parts)

            def readable(self):
                """Expose the binary stream capability used by consumers."""
                return True

        rows = iter_rows(ChunkedStream(), (1, 1, 1, 1), [])
        self.assertEqual(next(rows), (1, {1: (Decimal(1), None, False)}))
        with self.assertRaises(ValueError):
            list(rows)

    def test_rejects_wrong_namespace_dtd_and_unsupported_root(self):
        """Reject strict namespaces, DTDs, and the wrong shared-string root."""
        strict_ns = (
            b'<worksheet xmlns="http://purl.oclc.org/ooxml/spreadsheetml/main">'
            b'<sheetData/></worksheet>'
        )
        with self.assertRaises(ValueError):
            self.parse(strict_ns)
        with self.assertRaises(ValueError):
            self.parse(b'<!DOCTYPE worksheet [<!ENTITY x "1">]>' + worksheet('<sheetData/>'))
        with self.assertRaises(ValueError):
            list(read_strings(BytesIO(worksheet('<row r="1"/>'))))

    def test_rejects_merges_and_array_formulas_overlapping_selection(self):
        """Fail closed when merges or array formulas affect selected cells."""
        merge = worksheet('<row r="1"/>', '<mergeCells><mergeCell ref="B2:C3"/></mergeCells>')
        self.assertEqual(self.parse(merge, (1, 1, 1, 1)), [(1, {})])
        overlap = worksheet('<row r="1"/>', '<mergeCells><mergeCell ref="A1:B2"/></mergeCells>')
        with self.assertRaises(ValueError):
            self.parse(overlap, (2, 2, 3, 3))
        array = worksheet(
            '<row r="1"><c r="A1"><f t="array" ref="A1:B2">SUM(A1:B2)</f>'
            '<v>1</v></c></row>'
        )
        with self.assertRaises(ValueError):
            self.parse(array, (2, 2, 3, 3))

    def test_scan_merges_returns_unclipped_intersections_without_decoding_cells(self):
        """Collect ordered ranges intersecting bounds without decoding cell text."""
        source = worksheet(
            '<row r="1"><c r="A1"><v>not-decoded</v></c></row>',
            '<mergeCells><mergeCell ref="A1:D3"/>'
            '<mergeCell ref="C2:E2"/><mergeCell ref="H8:I9"/></mergeCells>',
        )
        bounds = (2, 2, 2, 4)
        with patch("tabular_sheet_rows._decode_cell", side_effect=AssertionError):
            merges = scan_merges(BytesIO(source), bounds)
        self.assertEqual(merges, [(1, 1, 3, 4), (2, 3, 2, 5)])

    def test_scan_merges_rejects_malformed_ranges_and_repeated_sections(self):
        """Reject invalid range syntax, singleton merges, and duplicate sections."""
        for reference in ("A1", "A1:A1", "B2:A1", "XFE1:XFE2", "A0:B1"):
            source = worksheet(
                '<row r="1"/>',
                f'<mergeCells><mergeCell ref="{reference}"/></mergeCells>',
            )
            with self.subTest(reference=reference), self.assertRaises(ValueError):
                scan_merges(BytesIO(source), (1, 1, 2, 2))
        repeated = worksheet(
            '<row r="1"/>',
            '<mergeCells><mergeCell ref="A1:B2"/></mergeCells>'
            '<mergeCells><mergeCell ref="C1:D2"/></mergeCells>',
        )
        with self.assertRaises(ValueError):
            scan_merges(BytesIO(repeated), (1, 1, 2, 2))

    def test_scan_merges_rejects_too_many_merges_dtd_and_truncated_xml(self):
        """Keep scan counts bounded and apply the shared XML completeness guards."""
        source = worksheet(
            '<row r="1"/>',
            '<mergeCells><mergeCell ref="A1:B2"/>'
            '<mergeCell ref="C1:D2"/></mergeCells>',
        )
        with patch("tabular_sheet_rows.MAX_MERGES", 1):
            with self.assertRaises(ValueError):
                scan_merges(BytesIO(source), (8, 8, 9, 9))
        dtd = b'<!DOCTYPE worksheet [<!ENTITY x "1">]>' + worksheet('<row r="1"/>')
        with self.assertRaises(ValueError):
            scan_merges(BytesIO(dtd), (1, 1, 2, 2))
        truncated = b'<worksheet xmlns="' + MAIN.encode() + b'"><sheetData/>'
        with self.assertRaises(ValueError):
            scan_merges(BytesIO(truncated), (1, 1, 2, 2))

    def test_iter_rows_accepts_only_ordered_pre_scanned_intersections(self):
        """Allow selected merges only when the complete ordered scan is repeated."""
        source = worksheet(
            '<row r="2"/>',
            '<mergeCells><mergeCell ref="A1:D3"/>'
            '<mergeCell ref="C2:E2"/><mergeCell ref="H8:I9"/></mergeCells>',
        )
        bounds = (2, 2, 2, 4)
        merges = scan_merges(BytesIO(source), bounds)
        self.assertEqual(
            list(iter_rows(BytesIO(source), bounds, [], merges=merges)),
            [(2, {})],
        )

    def test_iter_rows_rejects_extra_missing_mismatched_and_reordered_merges(self):
        """Match every intersecting worksheet range exactly and in source order."""
        one_merge = worksheet(
            '<row r="2"/>',
            '<mergeCells><mergeCell ref="A1:B2"/></mergeCells>',
        )
        bounds = (2, 2, 3, 3)
        invalid_lists = (
            [],
            [(1, 1, 3, 3)],
            [(1, 1, 2, 2), (2, 2, 3, 3)],
        )
        for merges in invalid_lists:
            with self.subTest(merges=merges), self.assertRaises(ValueError):
                list(iter_rows(BytesIO(one_merge), bounds, [], merges=merges))

        two_merges = worksheet(
            '<row r="2"/>',
            '<mergeCells><mergeCell ref="A1:B2"/>'
            '<mergeCell ref="C2:D3"/></mergeCells>',
        )
        with self.assertRaises(ValueError):
            list(iter_rows(
                BytesIO(two_merges),
                bounds,
                [],
                merges=[(2, 3, 3, 4), (1, 1, 2, 2)],
            ))

    def test_unsupported_formula_on_selected_cell_is_marked(self):
        """Mark formula types whose cache semantics are not supported."""
        source = worksheet(
            '<row r="1"><c r="A1"><f t="normal">1+1</f><v>2</v></c>'
            '<c r="B1"><f t="future">1+1</f><v>2</v></c></row>'
        )
        values = self.parse(source)[0][1]
        self.assertEqual(values[1], (Decimal(2), None, True))
        self.assertEqual(values[2], (None, "unsupported_formula", True))

    def test_enforces_depth_node_and_text_limits(self):
        """Enforce configured XML and text limits through streaming callbacks."""
        with patch("tabular_sheet_rows.MAX_XML_DEPTH", 2):
            with self.assertRaises(ValueError):
                self.parse(worksheet('<row r="1"/>'))
        with patch("tabular_sheet_rows.MAX_XML_NODES", 2):
            with self.assertRaises(ValueError):
                self.parse(worksheet('<row r="1"/>'))
        with patch("tabular_sheet_rows.MAX_CELL_TEXT", 4):
            with self.assertRaises(ValueError):
                self.parse(worksheet('<row r="1"><c r="A1"><v>12345</v></c></row>'))
        with patch("tabular_sheet_rows.MAX_SHARED_STRING_TEXT", 4):
            with self.assertRaises(ValueError):
                read_strings(BytesIO(
                    f'<sst xmlns="{MAIN}"><si><t>12345</t></si></sst>'.encode()
                ))


if __name__ == "__main__":
    unittest.main()
