"""Focused tests for bounded PDF bookmark, TOC, and keyword location helpers."""

from __future__ import annotations

from io import BytesIO
import json
from pathlib import Path
import sys
import unittest

import pdfplumber


SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
from pdf_locator import (
    MAX_MATCH_BLOCK_BYTES,
    MAX_SEARCH_TERMS,
    parse_printed_toc,
    read_search_page,
)
from pdf_bookmarks import read_bookmarks


def _pdf_fixture(
    pages: tuple[tuple[tuple[int, int, str], ...], ...] = ((),),
    *,
    crops: tuple[tuple[int, int, int, int] | None, ...] | None = None,
    outlines: tuple[dict[str, object], ...] = (),
    named_destinations: tuple[tuple[str, str, int], ...] = (),
    utf8_named_destinations: bool = False,
) -> bytes:
    """Create a small valid PDF with one-byte ToUnicode text and optional outlines."""
    glyph_codes: dict[str, int] = {}
    for page in pages:
        for _, _, text in page:
            for character in text:
                if character not in glyph_codes:
                    next_code = len(glyph_codes) + 1
                    if next_code > 255:
                        raise ValueError("fixture uses more than 255 distinct glyphs")
                    glyph_codes[character] = next_code

    streams = []
    for page in pages:
        commands = []
        for x, y, text in page:
            encoded = "".join(f"{glyph_codes[character]:02X}" for character in text)
            commands.append(f"BT /F1 12 Tf 1 0 0 1 {x} {y} Tm <{encoded}> Tj ET\n")
        streams.append("".join(commands).encode("ascii"))

    page_start = 4
    page_objects = [page_start + 2 * index for index in range(len(pages))]
    next_object = page_start + 2 * len(pages)
    cmap_object = next_object if glyph_codes else None
    if cmap_object is not None:
        next_object += 1
    outline_root = next_object if outlines else None
    if outline_root is not None:
        next_object += 1 + len(outlines)
    objects: list[bytes | None] = [None] * (next_object - 1)

    catalog = b"<< /Type /Catalog /Pages 2 0 R"
    if outline_root is not None:
        catalog += f" /Outlines {outline_root} 0 R /PageMode /UseOutlines".encode("ascii")
    legacy_destinations = [
        f"/{name} [{page_objects[page_index]} 0 R /Fit]"
        for name, location, page_index in named_destinations
        if location == "legacy"
    ]
    if legacy_destinations:
        catalog += (" /Dests << " + " ".join(legacy_destinations) + " >>").encode("ascii")
    tree_destinations = []
    for name, location, page_index in named_destinations:
        if location != "tree":
            continue
        key = f"({name})"
        if utf8_named_destinations:
            encoded_name = b"\xef\xbb\xbf" + name.encode("utf-8")
            key = f"<{encoded_name.hex().upper()}>"
        tree_destinations.append(f"{key} [{page_objects[page_index]} 0 R /Fit]")
    if tree_destinations:
        # Exercise a /Kids path before reaching the name-tree leaf.
        catalog += (
            " /Names << /Dests << /Kids [<< /Names ["
            + " ".join(tree_destinations)
            + "] >>] >> >>"
        ).encode("ascii")
    objects[0] = catalog + b" >>"
    kids = " ".join(f"{number} 0 R" for number in page_objects)
    objects[1] = f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode("ascii")
    font = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica"
    if cmap_object is not None:
        font += f" /ToUnicode {cmap_object} 0 R".encode("ascii")
    objects[2] = font + b" >>"

    for index, (page_lines, stream) in enumerate(zip(pages, streams)):
        page_object = page_objects[index]
        stream_object = page_object + 1
        crop = None if crops is None else crops[index]
        crop_entry = "" if crop is None else f" /CropBox [{crop[0]} {crop[1]} {crop[2]} {crop[3]}]"
        page_body = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 400]{crop_entry} "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {stream_object} 0 R >>"
        ).encode("ascii")
        objects[page_object - 1] = page_body
        objects[stream_object - 1] = (
            f"<< /Length {len(stream)} >>\nstream\n".encode("ascii") + stream + b"endstream"
        )

    if cmap_object is not None:
        entries = "\n".join(
            f"<{code:02X}> <{ord(character):04X}>" for character, code in glyph_codes.items()
        )
        cmap = (
            "begincmap\n1 begincodespacerange\n<00> <FF>\nendcodespacerange\n"
            f"{len(glyph_codes)} beginbfchar\n{entries}\nendbfchar\nendcmap\n"
        ).encode("ascii")
        objects[cmap_object - 1] = (
            f"<< /Length {len(cmap)} >>\nstream\n".encode("ascii") + cmap + b"endstream"
        )

    if outline_root is not None:
        node_ids = {index: outline_root + 1 + index for index in range(len(outlines))}
        groups: dict[int | None, list[int]] = {}
        for index, outline in enumerate(outlines):
            parent = outline.get("parent")
            groups.setdefault(parent if isinstance(parent, int) else None, []).append(index)
        root_group = groups.get(None, [])
        root_first = node_ids[root_group[0]]
        root_last = node_ids[root_group[-1]]
        objects[outline_root - 1] = (
            f"<< /Type /Outlines /First {root_first} 0 R /Last {root_last} 0 R "
            f"/Count {len(outlines)} >>"
        ).encode("ascii")
        for parent_index, members in groups.items():
            parent_id = outline_root if parent_index is None else node_ids[parent_index]
            for offset, index in enumerate(members):
                outline = outlines[index]
                title_text = str(outline["title"])
                if outline.get("utf8_title"):
                    title = (b"\xef\xbb\xbf" + title_text.encode("utf-8")).hex().upper()
                else:
                    title = "FEFF" + title_text.encode("utf-16-be").hex().upper()
                body = f"<< /Title <{title}> /Parent {parent_id} 0 R".encode("ascii")
                if offset:
                    body += f" /Prev {node_ids[members[offset - 1]]} 0 R".encode("ascii")
                if outline.get("cycle_next"):
                    body += f" /Next {node_ids[index]} 0 R".encode("ascii")
                elif offset + 1 < len(members):
                    body += f" /Next {node_ids[members[offset + 1]]} 0 R".encode("ascii")
                if outline.get("external"):
                    body += b" /A << /S /URI /URI (https://example.invalid) >>"
                elif outline.get("action") == "goto":
                    page_index = int(outline.get("page", 0))
                    body += (
                        f" /A << /S /GoTo /D [{page_objects[page_index]} 0 R /Fit] >>"
                    ).encode("ascii")
                elif "named" in outline:
                    if outline.get("named_utf8"):
                        named = str(outline["named"]).encode("utf-8")
                        body += b" /Dest (\xef\xbb\xbf" + named + b")"
                    else:
                        body += f" /Dest /{outline['named']}".encode("ascii")
                else:
                    page_index = int(outline.get("page", 0))
                    body += f" /Dest [{page_objects[page_index]} 0 R /Fit]".encode("ascii")
                children = groups.get(index, [])
                if children:
                    body += (
                        f" /First {node_ids[children[0]]} 0 R /Last {node_ids[children[-1]]} 0 R "
                        f"/Count {len(children)}"
                    ).encode("ascii")
                body += b" >>"
                objects[node_ids[index] - 1] = body

    if any(body is None for body in objects):
        raise AssertionError("fixture PDF object table has an unassigned object")
    output = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for number, body in enumerate(objects, start=1):
        assert body is not None
        offsets.append(len(output))
        output.extend(f"{number} 0 obj\n".encode("ascii"))
        output.extend(body)
        output.extend(b"\nendobj\n")
    xref = len(output)
    output.extend(f"xref\n0 {len(offsets)}\n".encode("ascii"))
    output.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        output.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    output.extend(
        f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode("ascii")
    )
    return bytes(output)


class PDFLocatorTests(unittest.TestCase):
    """Tests for bounded bookmark, printed-TOC, and keyword lookup."""

    def _search(self, data: bytes, page_number: int, terms: tuple[str, ...]):
        with pdfplumber.open(BytesIO(data)) as pdf:
            return read_search_page(pdf.pages[page_number - 1], terms)

    def _toc(self, data: bytes, page_number: int = 1):
        with pdfplumber.open(BytesIO(data)) as pdf:
            return parse_printed_toc(pdf.pages[page_number - 1])

    def _bookmarks(self, data: bytes):
        with pdfplumber.open(BytesIO(data)) as pdf:
            return read_bookmarks(pdf)

    def test_bookmarks_read_internal_destinations_and_ignore_external_actions(self):
        """Verify that bookmarks read internal destinations and ignore external actions."""
        data = _pdf_fixture(
            pages=((), ()),
            outlines=(
                {"title": "财务报告", "page": 1},
                {"title": "外部链接", "external": True},
            ),
        )
        blocks, issues = self._bookmarks(data)
        self.assertEqual(issues, [])
        self.assertEqual(
            blocks,
            [
                {"heading": {"title": "财务报告", "source": "bookmark", "level": 0, "target_page": 2}},
                {"heading": {"title": "外部链接", "source": "bookmark", "level": 0}},
            ],
        )

    def test_bookmarks_are_empty_normally_and_malformed_inputs_are_reported(self):
        """Verify that bookmarks are empty normally and malformed inputs are reported."""
        self.assertEqual(self._bookmarks(_pdf_fixture()), ([], []))
        self.assertEqual(read_bookmarks(object()), ([], ["bookmark_unreadable"]))

    def test_bookmarks_resolve_internal_goto_and_both_named_destination_forms(self):
        """Resolve internal GoTo actions and old and name-tree named destinations."""
        data = _pdf_fixture(
            pages=((), ()),
            outlines=(
                {"title": "内部动作", "action": "goto", "page": 0},
                {"title": "旧式目标", "named": "LegacyTarget"},
                {"title": "名称树目标", "named": "TreeTarget", "named_utf8": True},
            ),
            named_destinations=(
                ("LegacyTarget", "legacy", 1),
                ("TreeTarget", "tree", 0),
            ),
            utf8_named_destinations=True,
        )
        blocks, issues = self._bookmarks(data)
        self.assertEqual(issues, [])
        self.assertEqual(
            [block["heading"]["target_page"] for block in blocks],
            [1, 2, 1],
        )

    def test_invalid_named_destination_key_does_not_hide_later_valid_keys(self):
        """Skip an oversized key, keep its diagnostic, and index later valid names."""
        data = _pdf_fixture(
            pages=((), ()),
            outlines=({"title": "可用旧式目标", "named": "LegacyTarget"},),
            named_destinations=(
                ("X" * 257, "legacy", 0),
                ("LegacyTarget", "legacy", 1),
            ),
        )
        blocks, issues = self._bookmarks(data)
        self.assertEqual(issues, ["bookmark_limit"])
        self.assertEqual(blocks[0]["heading"]["target_page"], 2)

    def test_bookmark_cycle_reports_unreadable_and_keeps_prior_valid_entries(self):
        """A cyclic /Next link stops safely after retaining the first valid entry."""
        data = _pdf_fixture(
            pages=((),),
            outlines=(
                {"title": "有效书签", "page": 0, "cycle_next": True},
                {"title": "不可达书签", "page": 0},
            ),
        )
        blocks, issues = self._bookmarks(data)
        self.assertEqual(issues, ["bookmark_unreadable"])
        self.assertEqual(
            blocks,
            [
                {
                    "heading": {
                        "title": "有效书签",
                        "source": "bookmark",
                        "level": 0,
                        "target_page": 1,
                    }
                }
            ],
        )

    def test_bookmark_title_utf8_bytes_remain_bounded_after_decoding(self):
        """Decoded multibyte titles stay within the serialized bookmark byte cap."""
        data = _pdf_fixture(
            pages=((),),
            outlines=({"title": "中" * 300, "page": 0, "utf8_title": True},),
        )
        blocks, issues = self._bookmarks(data)
        self.assertEqual(issues, ["bookmark_limit"])
        self.assertEqual(len(blocks), 1)
        title = blocks[0]["heading"]["title"]
        self.assertLessEqual(len(title.encode("utf-8")), 512)

    def test_bookmark_titles_decode_pdf_20_utf8_bom(self):
        """Decode a PDF 2.0 UTF-8 BOM bookmark title as UTF-8."""
        data = _pdf_fixture(
            pages=((),),
            outlines=({"title": "UTF8书签", "page": 0, "utf8_title": True},),
        )
        blocks, issues = self._bookmarks(data)
        self.assertEqual(issues, [])
        self.assertEqual(blocks[0]["heading"]["title"], "UTF8书签")

    def test_search_matches_cjk_spacing_casefold_nfkc_and_multiple_terms(self):
        """Verify search handles CJK spacing, case folding, NFKC normalization, and multiple terms."""
        data = _pdf_fixture(
            pages=((
                (35, 350, "参见 第八节 财务报告"),
                (35, 320, "公 司 财 务 报 表 主 要 项 目 注 释"),
                (35, 290, "ＮＦＫＣ ＡＢＣ"),
            ),)
        )
        blocks, issues = self._search(
            data,
            1,
            ("第八节财务报告", "公司财务报表主要项目注释", "nfkc abc"),
        )
        self.assertEqual(issues, [])
        matched = [term for block in blocks for term in block["match"]["terms"]]
        self.assertEqual(set(matched), {"第八节财务报告", "公司财务报表主要项目注释", "nfkc abc"})
        self.assertTrue(any("第八节 财务报告" in block["match"]["text"] for block in blocks))
        incomplete, incomplete_issues = self._search(
            data, 1, ("公司财务报表主要项目注释", "营业收入和营业成本")
        )
        self.assertEqual((incomplete, incomplete_issues), ([], []))

    def test_search_joins_nearby_wrapped_lines_but_not_separate_columns(self):
        """Verify that search joins nearby wrapped lines but not separate columns."""
        data = _pdf_fixture(
            pages=((
                (50, 350, "营业收入和"),
                (280, 350, "营业成本"),
                (50, 335, "营业成本情况"),
            ),)
        )
        blocks, issues = self._search(data, 1, ("营业收入和营业成本",))
        self.assertEqual(issues, [])
        self.assertTrue(any("营业收入和\n营业成本情况" in block["match"]["text"] for block in blocks))

        distant_columns = _pdf_fixture(
            pages=(((50, 350, "营业收入和"), (280, 350, "营业成本")),)
        )
        self.assertEqual(self._search(distant_columns, 1, ("营业收入和营业成本",)), ([], []))

    def test_search_respects_cropbox_and_trusts_a_blank_page(self):
        """Verify that search respects CropBox and trusts a blank page."""
        data = _pdf_fixture(
            pages=((
                (35, 350, "VISIBLE TARGET"),
                (35, 50, "CROPPED TARGET"),
            ),),
            crops=((0, 100, 400, 400),),
        )
        blocks, issues = self._search(data, 1, ("TARGET",))
        self.assertEqual(issues, [])
        self.assertEqual(len(blocks), 1)
        self.assertIn("VISIBLE TARGET", blocks[0]["match"]["text"])
        self.assertNotIn("CROPPED", blocks[0]["match"]["text"])

        blank, blank_issues = self._search(_pdf_fixture(), 1, ("missing",))
        self.assertEqual((blank, blank_issues), ([], []))

    def test_search_limits_terms_and_serialized_record_bytes(self):
        """Verify that search limits terms and serialized record bytes."""
        text = "前文 " + ("公司财务报表主要项目注释" * 500) + " 结束"
        data = _pdf_fixture(pages=(((25, 350, text),),))
        blocks, issues = self._search(data, 1, ("公司财务报表主要项目注释",))
        self.assertIn("search_match_limit", issues)
        self.assertTrue(blocks)
        for block in blocks:
            self.assertLessEqual(len(json.dumps(block, ensure_ascii=False, separators=(",", ":")).encode("utf-8")), MAX_MATCH_BLOCK_BYTES)
        too_many, too_many_issues = self._search(data, 1, tuple(f"T{i}" for i in range(MAX_SEARCH_TERMS + 1)))
        self.assertEqual(too_many, [])
        self.assertEqual(too_many_issues, ["search_term_limit"])
        truncated, truncated_issues = self._search(data, 1, ("x" * 65,))
        self.assertEqual(truncated, [])
        self.assertEqual(truncated_issues, ["search_term_limit"])

    def test_printed_toc_uses_heading_and_geometrically_adjacent_label(self):
        """Verify printed-TOC lookup needs a heading and a geometrically adjacent page label."""
        data = _pdf_fixture(
            pages=((
                (150, 360, "目 录"),
                (60, 320, "第一节 释义"),
                (340, 330, "8"),
                (60, 290, "第八节 财务报告"),
            ),)
        )
        blocks, issues = self._toc(data)
        self.assertEqual(issues, [])
        self.assertEqual(
            blocks,
            [
                {"heading": {"title": "第一节 释义", "source": "printed_toc", "printed_page": "8"}},
                {"heading": {"title": "第八节 财务报告", "source": "printed_toc"}},
            ],
        )

    def test_non_toc_page_does_not_infer_headings(self):
        """Verify a non-TOC page produces no inferred headings."""
        data = _pdf_fixture(pages=(((30, 350, "第八节 财务报告"), (340, 350, "363")),))
        self.assertEqual(self._toc(data), ([], []))

    def test_empty_and_invalid_page_searches_return_fixed_diagnostics(self):
        """Verify that empty and invalid page searches return fixed diagnostics."""
        self.assertEqual(read_search_page(None, ("x",)), ([], ["search_text_unavailable"]))
        self.assertEqual(read_search_page(None, ("x" * 65,)), ([], ["search_term_limit"]))


if __name__ == "__main__":
    unittest.main()
