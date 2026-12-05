"""Focused tests for the bounded pdfplumber page projection."""

from __future__ import annotations

import io
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import pdfplumber

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pdf_projection import MAX_PAGE_CHARACTERS, project_page, project_page_with_metadata
from pdf_paging import ProjectedRows
from pdf_table_details import link_previous_table, unit_at


def _pdf_text(x: int, y: int, text: str, size: int = 12) -> str:
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    return f"BT /F1 {size} Tf 1 0 0 1 {x} {y} Tm ({escaped}) Tj ET\n"


def _pdf_line(x1: int, y1: int, x2: int, y2: int) -> str:
    return f"{x1} {y1} m {x2} {y2} l S\n"


def _minimal_pdf(
    content: str,
    cropbox: tuple[int, int, int, int] | None = None,
    unicode_map: dict[str, str] | None = None,
) -> bytes:
    stream = content.encode("ascii")
    page_boxes = "/MediaBox [0 0 400 400]"
    if cropbox is not None:
        page_boxes += f" /CropBox [{cropbox[0]} {cropbox[1]} {cropbox[2]} {cropbox[3]}]"
    font_map = b" /ToUnicode 6 0 R" if unicode_map else b""
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            f"<< /Type /Page /Parent 2 0 R {page_boxes} "
            "/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>"
        ).encode("ascii"),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica" + font_map + b" >>",
        f"<< /Length {len(stream)} >>\nstream\n".encode("ascii") + stream + b"endstream",
    ]
    if unicode_map:
        mapping = "\n".join(f"<{ord(src):02X}> <{ord(dst):04X}>" for src, dst in unicode_map.items())
        cmap = (
            f"begincmap\n1 begincodespacerange\n<00> <FF>\nendcodespacerange\n"
            f"{len(unicode_map)} beginbfchar\n{mapping}\nendbfchar\nendcmap\n"
        ).encode("ascii")
        objects.append(f"<< /Length {len(cmap)} >>\nstream\n".encode("ascii") + cmap + b"endstream")
    output = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for number, obj in enumerate(objects, start=1):
        offsets.append(len(output))
        output.extend(f"{number} 0 obj\n".encode("ascii"))
        output.extend(obj)
        output.extend(b"\nendobj\n")
    xref_offset = len(output)
    output.extend(f"xref\n0 {len(offsets)}\n".encode("ascii"))
    output.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        output.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    output.extend(
        f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_offset}\n%%EOF\n".encode("ascii")
    )
    return bytes(output)


class _FakeTable:
    def __init__(self, bbox, cells):
        self.bbox = bbox
        self.rows = [_FakeRow(row) for row in cells]


class _FakeRow:
    def __init__(self, cells):
        self.cells = cells


class _FakePage:
    """Small API double for boundary cases that are awkward to encode in PDF."""


    def __init__(self, *, words=(), tables=(), chars=(), images=(), lines=(), rects=(), curves=(), edges=None, bbox=(0.0, 0.0, 400.0, 400.0)):
        self.bbox = bbox
        self.cropbox = self.bbox
        self.chars = chars
        self.images = images
        self.lines = lines
        self.rects = rects
        self.curves = curves
        self.edges = [] if edges is None else edges
        self.words = list(words)
        self.tables = list(tables)
        self.find_called = False

    def crop(self, bbox, strict=False):
        """Return the page double unchanged for crop operations."""
        del bbox, strict
        return self

    def dedupe_chars(self, **kwargs):
        """Return the page double unchanged during character deduplication."""
        del kwargs
        return self

    def extract_words(self, **kwargs):
        """Return configured words or derive words from the fake page characters."""
        return self.words or pdfplumber.utils.extract_words(self.chars, **kwargs)

    def find_tables(self, table_settings):
        """Record table-search use and return the configured table fixtures."""
        del table_settings
        self.find_called = True
        return self.tables


def _word(text: str, x0: float, top: float, x1: float, bottom: float):
    return {"text": text, "x0": x0, "top": top, "x1": x1, "bottom": bottom}


def _glyph(text: str, x0: float, top: float, x1: float, bottom: float):
    return dict(_word(text, x0, top, x1, bottom), doctop=top, upright=True, width=x1 - x0, height=bottom - top)


class PageProjectionTests(unittest.TestCase):
    """Regression tests for page text, tables, and extraction gaps."""

    def _project_pdf(self, content: str, cropbox=None, unicode_map=None):
        with pdfplumber.open(io.BytesIO(_minimal_pdf(content, cropbox, unicode_map))) as pdf:
            return project_page(pdf.pages[0])

    def test_prose_is_projected_in_visual_order(self):
        """Verify that prose is projected in visual order."""
        blocks, issues = self._project_pdf(_pdf_text(30, 360, "First line") + _pdf_text(30, 340, "Second line"))
        self.assertEqual(blocks, ["First line\nSecond line"])
        self.assertEqual(issues, [])

    def test_cropbox_excludes_text_outside_visible_page(self):
        """Verify that CropBox excludes text outside visible page."""
        content = _pdf_text(20, 350, "VISIBLE") + _pdf_text(20, 50, "OUTSIDE")
        blocks, issues = self._project_pdf(content, cropbox=(0, 100, 400, 400))
        self.assertEqual(blocks, ["VISIBLE"])
        self.assertEqual(issues, [])

    def test_duplicate_chars_are_removed_and_safe_columns_read_down_each_column(self):
        """Verify that duplicate chars are removed and safe columns read down each column."""
        content = (
            _pdf_text(30, 360, "Echo")
            + _pdf_text(30, 360, "Echo")
            + _pdf_text(30, 330, "Left one")
            + _pdf_text(240, 330, "Right one")
            + _pdf_text(30, 305, "Left two")
            + _pdf_text(240, 305, "Right two")
        )
        blocks, issues = self._project_pdf(content)
        self.assertEqual(blocks, ["Echo\nLeft one\nLeft two", "Right one\nRight two"])
        self.assertEqual(issues, [])

    def test_two_column_prose_keeps_reading_order_next_to_a_table(self):
        """Verify two-column prose keeps reading order beside a table."""
        content = (_pdf_text(25, 355, 'Left first') + _pdf_text(235, 355, 'Right first')
                   + _pdf_text(25, 333, 'Left second') + _pdf_text(235, 333, 'Right second'))
        for x in (40, 180, 360):
            content += _pdf_line(x, 155, x, 265)
        for y in (155, 205, 265):
            content += _pdf_line(40, y, 360, y)
        content += _pdf_text(55, 245, 'Account') + _pdf_text(200, 245, 'Value')
        content += _pdf_text(55, 179, 'Fees') + _pdf_text(200, 179, '42')
        blocks, issues = self._project_pdf(content)
        self.assertEqual(issues, [])
        self.assertEqual(blocks, ['Left first\nLeft second', 'Right first\nRight second', [['Account', 'Value'], ['Fees', '42']]])

    def test_repeated_headers_supply_a_candidate_only_between_page_edges(self):
        """Verify that repeated headers supply a candidate only between page edges."""
        earlier = ProjectedRows([['Name', 'Value'], ['A', '12']])
        current = ProjectedRows([['Name', 'Value'], ['B', '15']])
        earlier.details = {'header_rows': 1, 'bbox': [0.10, 0.45, 0.90, 0.80], 'unit': 'USD'}
        current.details = {'header_rows': 1, 'bbox': [0.10, 0.12, 0.90, 0.40], 'unit': 'EUR'}
        link_previous_table([current], 2, lambda: [earlier])
        self.assertNotIn('continues_from', current.details)
        current.details['unit'] = 'USD'
        link_previous_table([current], 2, lambda: [earlier])
        self.assertEqual(current.details['continues_from'], {'page': 1, 'table': 1, 'evidence': 'repeated_headers'})

    def test_table_unit_does_not_leak_from_a_distant_local_caption(self):
        """Verify that table unit does not leak from a distant local caption."""
        page = (0, 0, 600, 800)
        self.assertEqual(unit_at([(80, '人民币千元')], 490, page), '人民币千元')
        self.assertEqual(unit_at([(350, '万元')], 390, page), '万元')
        self.assertIsNone(unit_at([(350, '万元')], 650, page))

    def test_ruled_table_is_extracted_without_repeating_cell_prose(self):
        """Verify that ruled table is extracted without repeating cell prose."""
        content = _pdf_text(40, 350, "Before table")
        for x in (40, 180, 360):
            content += _pdf_line(x, 180, x, 300)
        for y in (180, 240, 300):
            content += _pdf_line(40, y, 360, y)
        content += _pdf_text(50, 280, "Name")
        content += _pdf_text(190, 280, "Value")
        content += _pdf_text(50, 220, "Ada")
        content += _pdf_text(190, 220, "42")
        blocks, issues = self._project_pdf(content)
        self.assertEqual(blocks, ["Before table", [["Name", "Value"], ["Ada", "42"]]])
        self.assertEqual(issues, [])

    def test_only_clear_numeric_footer_after_table_is_separated(self):
        """Verify that only clear numeric footer after table is separated."""
        content = _pdf_text(50, 280, "Top") + _pdf_text(50, 220, "42")
        for x in (40, 180, 360):
            content += _pdf_line(x, 180, x, 300)
        for y in (180, 240, 300):
            content += _pdf_line(40, y, 360, y)

        for x, y, footer in ((197, 25, "007"), (50, 25, None), (197, 160, None)):
            with self.subTest(x=x, y=y), pdfplumber.open(
                io.BytesIO(_minimal_pdf(content + _pdf_text(x, y, "007")))
            ) as pdf:
                page = pdf.pages[0]
                standard, _ = project_page(page)
                blocks, issues, label = project_page_with_metadata(page, separate_footer=True)
                self.assertEqual(standard[-1], "007")
                self.assertEqual(standard[0], [["Top", ""], ["42", ""]])
                self.assertEqual(issues, [])
                self.assertEqual(label, footer)
                self.assertEqual(blocks, standard if footer is None else standard[:-1])

    def test_mixed_cell_glyphs_are_removed_before_prose_word_grouping(self):
        """Verify that mixed cell glyphs are removed before prose word grouping."""
        content = "".join(_pdf_line(x, 100, x, 230) for x in (40, 200, 360))
        content += "".join(_pdf_line(40, y, 360, y) for y in (100, 160, 230))
        # The 2–3 pt gaps split words in the prose path and join them in a cell.
        content += _pdf_text(50, 200, "A") + _pdf_text(61, 200, "G")
        content += _pdf_text(210, 200, "55") + _pdf_text(226, 200, "N")
        # One original word crosses the left table edge. Keep the outside X.
        content += _pdf_text(35, 130, "XZ")
        content += _pdf_text(50, 78, "A") + _pdf_text(60, 78, "G")
        blocks, issues = self._project_pdf(content, unicode_map={"G": "股", "N": "号"})
        self.assertEqual(blocks, [[["A股", "55号"], ["Z", ""]], "X\nA股"])
        self.assertEqual(issues, [])

    def test_shared_glyph_between_overlapping_candidates_stays_in_prose(self):
        """Verify that shared glyph between overlapping candidates stays in prose."""
        first = (0, 100, 100, 200)
        second = (95, 100, 195, 200)
        page = _FakePage(
            chars=[_glyph("shared", 94, 120, 102, 135)],
            tables=[_FakeTable(first, [[first]]), _FakeTable(second, [[second]])],
        )
        self.assertEqual(project_page(page), (["shared"], ["table_limit"]))

    def test_oversized_table_falls_back_to_prose_and_marks_limit(self):
        """Verify that oversized table falls back to prose and marks limit."""
        value = "x" * 1_800
        bbox = (0, 100, 200, 200)
        page = _FakePage(
            chars=[_glyph(value, 10, 110, 100, 125)],
            tables=[_FakeTable(bbox, [[bbox]])],
        )
        blocks, issues = project_page(page)
        self.assertEqual(blocks, [value])
        self.assertEqual(issues, ["table_limit"])

    def test_too_many_chars_stops_before_table_finding(self):
        """Verify that too many chars stops before table finding."""
        class _TooManyChars:
            def __len__(self):
                return MAX_PAGE_CHARACTERS + 1

            def __iter__(self):
                return iter(())

        page = _FakePage(chars=_TooManyChars())
        blocks, issues = project_page(page)
        self.assertEqual((blocks, issues), ([], ["page_limit"]))
        self.assertFalse(page.find_called)

    def test_edge_limit_stops_table_finding_but_retains_readable_text(self):
        """Verify that edge limit stops table finding but retains readable text."""
        edges = [
            {"x0": float(5 + index * 4), "top": 0, "x1": float(5 + index * 4), "bottom": 400, "width": 0, "height": 400, "orientation": "v"}
            for index in range(130)
        ]
        page = _FakePage(
            words=[_word("Readable", 10, 10, 80, 25)],
            lines=edges,
            edges=edges,
            bbox=(0.0, 0.0, 600.0, 400.0),
        )
        blocks, issues = project_page(page)
        self.assertEqual(blocks, ["Readable"])
        self.assertEqual(issues, ["table_limit"])
        self.assertFalse(page.find_called)

    def test_common_838_by_838_raw_table_edges_are_merged_before_gate(self):
        """Verify common 838-by-838 raw table edges are merged before the geometry gate."""
        table_bbox = (0.0, 90.0, 300.0, 210.0)
        rects = []
        edges = []
        for index in range(419):
            x0 = 20 + (index % 25) * 0.1
            top = 100 + (index % 25) * 0.1
            x1 = x0 + 100
            bottom = top + 50
            rect = {"x0": x0, "top": top, "x1": x1, "bottom": bottom, "width": 100, "height": 50, "object_type": "rect"}
            rects.append(rect)
            edges.extend(
                [
                    {"x0": x0, "top": top, "x1": x0, "bottom": bottom, "width": 0, "height": 50, "orientation": "v", "object_type": "rect_edge"},
                    {"x0": x1, "top": top, "x1": x1, "bottom": bottom, "width": 0, "height": 50, "orientation": "v", "object_type": "rect_edge"},
                    {"x0": x0, "top": top, "x1": x1, "bottom": top, "width": 100, "height": 0, "orientation": "h", "object_type": "rect_edge"},
                    {"x0": x0, "top": bottom, "x1": x1, "bottom": bottom, "width": 100, "height": 0, "orientation": "h", "object_type": "rect_edge"},
                ]
            )
        cell_bbox = (20.0, 100.0, 290.0, 200.0)
        page = _FakePage(
            chars=[_glyph("cell", 30, 110, 60, 125)],
            tables=[_FakeTable(table_bbox, [[cell_bbox]])],
            rects=rects,
            edges=edges,
        )
        blocks, issues = project_page(page)
        self.assertEqual(blocks, [[["cell"]]])
        self.assertEqual(issues, [])
        self.assertTrue(page.find_called)

    def test_images_and_vector_only_content_report_unread_issues(self):
        """Verify that images and vector only content report unread issues."""
        image = {"x0": 10, "top": 10, "x1": 80, "bottom": 80}
        line = {"x0": 10, "top": 10, "x1": 80, "bottom": 80, "orientation": None}
        page = _FakePage(images=[image], lines=[line], edges=[line])
        blocks, issues = project_page(page)
        self.assertEqual(blocks, [])
        self.assertEqual(issues, ["graphics_unread", "images_unread"])

    def test_image_count_limit_keeps_text_and_tables_without_inspecting_bboxes(self):
        """Verify that image count limit keeps text and tables without inspecting bboxes."""
        class _UninspectedImage(dict):
            def get(self, key, default=None):
                raise AssertionError("image bbox should not be inspected over the count limit")

        table_bbox = (10, 100, 200, 180)
        page = _FakePage(
            chars=[
                _glyph("Readable", 10, 10, 80, 25),
                _glyph("cell", 20, 120, 60, 135),
            ],
            images=[_UninspectedImage(), _UninspectedImage()],
            tables=[_FakeTable(table_bbox, [[table_bbox]])],
        )
        with patch("pdf_projection.MAX_PAGE_IMAGES", 1):
            blocks, issues = project_page(page)
        self.assertEqual(blocks, ["Readable", [["cell"]]])
        self.assertEqual(issues, ["image_limit", "images_unread"])

    def test_malformed_image_bbox_keeps_readable_text_and_tables(self):
        """Verify that malformed image bbox keeps readable text and tables."""
        table_bbox = (10, 100, 200, 180)
        page = _FakePage(
            chars=[
                _glyph("Readable", 10, 10, 80, 25),
                _glyph("cell", 20, 120, 60, 135),
            ],
            images=[{"x0": float("nan"), "top": 10, "x1": 80, "bottom": 80}],
            tables=[_FakeTable(table_bbox, [[table_bbox]])],
        )
        blocks, issues = project_page(page)
        self.assertEqual(blocks, ["Readable", [["cell"]]])
        self.assertEqual(issues, ["image_limit", "images_unread"])

    def test_residual_curve_threshold_keeps_text_and_reports_graphic_gap(self):
        """Verify that residual curve threshold keeps text and reports graphic gap."""
        curve = {
            "x0": 370.0,
            "top": 370.0,
            "x1": 400.0,
            "bottom": 400.0,
            "pts": [(370.0, 370.0), (400.0, 400.0)],
            "object_type": "curve",
        }
        page = _FakePage(words=[_word("Readable", 10, 10, 80, 25)], curves=[curve])
        blocks, issues = project_page(page)
        self.assertEqual(blocks, ["Readable"])
        self.assertEqual(issues, ["graphics_unread"])

    def test_subthreshold_residual_curve_does_not_create_graphic_gap(self):
        """Verify that subthreshold residual curve does not create graphic gap."""
        curve = {
            "x0": 370.0,
            "top": 370.0,
            "x1": 399.9,
            "bottom": 400.0,
            "pts": [(370.0, 370.0), (399.9, 400.0)],
            "object_type": "curve",
        }
        page = _FakePage(words=[_word("Readable", 10, 10, 80, 25)], curves=[curve])
        blocks, issues = project_page(page)
        self.assertEqual(blocks, ["Readable"])
        self.assertEqual(issues, [])

    def test_controls_are_normalized_and_encoding_gaps_are_reported(self):
        """Verify control characters are normalized and encoding gaps are reported."""
        page = _FakePage(words=[_word("A\x00B\ufffd (cid:12)", 10, 10, 100, 25)])
        blocks, issues = project_page(page)
        self.assertEqual(blocks, ["A B\ufffd (cid:12)"])
        self.assertEqual(issues, ["text_encoding"])

    def test_adjacent_cjk_words_are_not_separated_by_synthetic_spaces(self):
        """Verify that adjacent CJK words are not separated by synthetic spaces."""
        page = _FakePage(
            words=[_word("中", 10, 10, 20, 25), _word("文", 21, 10, 31, 25)]
        )
        blocks, issues = project_page(page)
        self.assertEqual(blocks, ["中文"])
        self.assertEqual(issues, [])

    def test_table_cell_line_breaks_are_preserved(self):
        """Verify that table cell line breaks are preserved."""
        bbox = (10, 100, 200, 180)
        page = _FakePage(
            chars=[_glyph("line one", 20, 120, 70, 135), _glyph("line two", 20, 140, 70, 155)],
            tables=[_FakeTable(bbox, [[bbox]])],
        )
        blocks, issues = project_page(page)
        self.assertEqual(blocks, [[["line one\nline two"]]])
        self.assertEqual(issues, [])

    def test_output_cap_returns_no_partial_blocks(self):
        """Verify that output cap returns no partial blocks."""
        page = _FakePage(words=[_word("x" * 100_001, 10, 10, 100, 25)])
        blocks, issues = project_page(page)
        self.assertEqual((blocks, issues), ([], ["page_limit"]))


if __name__ == "__main__":
    unittest.main()
