#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Build validated RtfDocument instances from declarative JSON specifications."""

import copy
import math
import re
import unicodedata
from typing import Any, Dict

from wps_rtf_builder import (
    FONT_FANGSONG,
    FONT_FANGSONG_GB2312,
    FONT_KAITI,
    FONT_KAITI_GB2312,
    FONT_MAP,
    FONT_SIMHEI,
    FONT_SIMSUN,
    FONT_TIMES,
    FONT_XIAOBIAOSONG,
    FONT_YAHEI,
    SUBTITLE_STYLE_ID,
    TITLE_STYLE_ID,
    RtfDocument,
    RtfParagraph,
    RtfRun,
    RtfTable,
    RtfTableCell,
    RtfTableRow,
    normalized_merges,
    resolve_font_index,
)

_PARAGRAPH_OPTIONS = {
    "align": "align",
    "space_before_pt": "space_before_pt",
    "space_after_pt": "space_after_pt",
    "indent_chars": "first_line_indent_chars",
    "line_spacing_exact_pt": "line_spacing_exact_pt",
    "line_spacing_mult": "line_spacing_mult",
    "widow_control": "widow_control",
    "keep_with_next": "keep_with_next",
    "keep_together": "keep_together",
    "page_break_before": "page_break_before",
    "left_indent_pt": "left_indent_pt",
    "right_indent_pt": "right_indent_pt",
    "first_line_indent_pt": "first_line_indent_pt",
    "tabs_pt": "tabs_pt",
}
_BLOCK_OPTIONS = {
    "title": {"type", "text"} | set(_PARAGRAPH_OPTIONS),
    "subtitle": {"type", "text"} | set(_PARAGRAPH_OPTIONS),
    "heading": {"type", "text", "level"} | set(_PARAGRAPH_OPTIONS),
    "paragraph": {"type", "text", "runs", *set(_PARAGRAPH_OPTIONS)},
    "list": {"type", "items", "ordered", "start"},
    "table": {"type", "rows", "header", "col_widths", "col_alignments", "repeat_header",
              "row_keep_together", "merges", "borders", "border_width_pt", "cell_styles", "header_rows"},
    "callout": {"type", "text"},
    "signature": {"type", "text"} | set(_PARAGRAPH_OPTIONS),
    "date": {"type", "text"} | set(_PARAGRAPH_OPTIONS),
    "page_break": {"type"},
}


def _warn_unknown(doc: RtfDocument, value: dict, supported: set, path: str) -> None:
    for key in value:
        if key not in supported:
            doc.spec_warning_count += 1
            if len(doc.spec_warnings) < 100:
                doc.spec_warnings.append({"code": "unsupported_option_ignored", "path": path + str(key)})


def table_cell_text(value: Any, path: str) -> str:
    """Unwrap plain text cells without printing metadata or parsing literal strings."""
    if isinstance(value, dict) and value.keys() == {"text"} and isinstance(value["text"], str):
        return value["text"]
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float)):
        return str(value)
    raise ValueError(f'{path}: expected a scalar text value or an object containing only a string "text"')


def _validate_spec(spec: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(spec, dict) or not isinstance(spec.get("blocks"), list) or not spec["blocks"]:
        raise ValueError("A nonempty blocks array is required")
    if spec.get("theme", "official") not in ("official", "business", "general"):
        raise ValueError("Unsupported theme")
    if "page_numbering" in spec and type(spec["page_numbering"]) is not bool:
        raise ValueError("page_numbering must be boolean")
    blocks = list(spec["blocks"])
    for block_index, block in enumerate(blocks):
        if not isinstance(block, dict) or block.get("type") not in _BLOCK_OPTIONS:
            raise ValueError("Unsupported block")
        if "text" in block and not isinstance(block["text"], str):
            raise ValueError("Block text must be a string")
        if block.get("type") == "table":
            rows = block.get("rows")
            if (not isinstance(rows, list) or not rows
                    or not all(isinstance(row, list) and row for row in rows)
                    or len({len(row) for row in rows}) != 1):
                raise ValueError("Tables require nonempty rectangular rows")
            if block.get("merges") and any(isinstance(cell, dict) for row in rows for cell in row):
                # Covered positions must be explicit empty strings in the original input.
                normalized_merges(rows, block["merges"], False)
            rows = [
                [table_cell_text(value, f"blocks[{block_index}].rows[{r_idx}][{c_idx}]")
                 for c_idx, value in enumerate(row)]
                for r_idx, row in enumerate(rows)
            ]
            blocks[block_index] = {**block, "rows": rows}
            cell_styles = block.get("cell_styles")
            if cell_styles is not None:
                if (not isinstance(cell_styles, list) or len(cell_styles) != len(rows)
                        or any(not isinstance(row, list) or len(row) != len(rows[0]) for row in cell_styles)):
                    raise ValueError("cell_styles must match the table rows and columns")
                for row_index, style_row in enumerate(cell_styles):
                    for column_index, cell_style in enumerate(style_row):
                        if not isinstance(cell_style, dict) or set(cell_style) - {"bg_color_idx", "paragraphs"}:
                            raise ValueError("Invalid table cell style")
                        background = cell_style.get("bg_color_idx", 0)
                        if type(background) is not int or not 0 <= background <= 256:
                            raise ValueError("bg_color_idx must be an integer from 0 to 256")
                        paragraphs = cell_style.get("paragraphs", [])
                        if not isinstance(paragraphs, list) or len(paragraphs) > 64:
                            raise ValueError("Cell paragraphs must contain at most 64 items")
                        for paragraph in paragraphs:
                            if (not isinstance(paragraph, dict)
                                    or set(paragraph) - {"align", "runs"}
                                    or paragraph.get("align", "left") not in ("left", "right", "center", "justify")):
                                raise ValueError("Invalid table cell paragraph style")
                            runs = paragraph.get("runs")
                            if not isinstance(runs, list) or len(runs) > 1024:
                                raise ValueError("Cell runs must contain at most 1024 items")
                            for run in runs:
                                if (not isinstance(run, dict) or set(run) - {"text", "bold", "size_pt", "color_idx"}
                                        or not isinstance(run.get("text"), str)
                                        or type(run.get("bold", False)) is not bool):
                                    raise ValueError("Invalid table cell text run")
                                size = run.get("size_pt", 12)
                                if type(size) not in (int, float) or not math.isfinite(size) or not 1 <= size <= 200:
                                    raise ValueError("Invalid table cell font size")
                                color_index = run.get('color_idx', 0)
                                if type(color_index) is not int or not 0 <= color_index <= 256:
                                    raise ValueError('Invalid table cell text color index')
                        styled_text = "\n".join(
                            "".join(run["text"] for run in paragraph.get("runs", []))
                            for paragraph in paragraphs
                        )
                        if styled_text != rows[row_index][column_index]:
                            raise ValueError("Styled table text does not match its cell value")
            if block.get('type') == 'table':
                header_rows = block.get("header_rows", [])
                if (not isinstance(header_rows, list) or len(header_rows) > len(rows)
                        or any(type(index) is not int or not 0 <= index < len(rows) for index in header_rows)
                        or len(set(header_rows)) != len(header_rows)):
                    raise ValueError("header_rows must be unique zero-based row indexes")
        if "align" in block and block["align"] not in ("left", "right", "center", "justify"):
            raise ValueError("Unsupported alignment")
        if block.get("type") == "heading" and (type(block.get("level", 1)) is not int or not 1 <= block.get("level", 1) <= 9):
            raise ValueError("heading level must be 1..9")
        tabs = block.get("tabs_pt", [])
        if not isinstance(tabs, list) or len(tabs) > 64:
            raise ValueError("tabs_pt must be a list of at most 64 left-tab positions")
        if any(type(t) not in (int, float) or not math.isfinite(t) or not 0 < t <= 1000 for t in tabs):
            raise ValueError("Tab positions must be finite positive points")
        if any(a >= b for a, b in zip(tabs, tabs[1:])):
            raise ValueError("Tab positions must be strictly increasing")
        if any(key in block for key in ("list_style", "list_level", "numbering")):
            raise ValueError("Native multilevel/automatic list numbering is unsupported; use literal lists")
        if block.get("type") == "list" and (type(block.get("start", 1)) is not int or not 1 <= block.get("start", 1) <= 1000000):
            raise ValueError("List start must be an integer from 1 to 1000000")
        for key in ("row_keep_together", "repeat_header", "header", "ordered", "widow_control", "keep_with_next", "keep_together", "page_break_before"):
            if key in block and type(block[key]) is not bool:
                raise ValueError("Expected boolean paragraph/table option")
        for run in block.get("runs", []):
            if not isinstance(run, dict) or not isinstance(run.get("text", ""), str):
                raise ValueError("Invalid text run")
            size = run.get("size_pt", 14)
            if type(size) not in (int, float) or not math.isfinite(size) or not 1 <= size <= 200:
                raise ValueError("Invalid run font size")
            color_index = run.get('color_idx', 0)
            if type(color_index) is not int or not 0 <= color_index <= 256:
                raise ValueError('Invalid run color index')
        for key in ("space_before_pt", "space_after_pt", "indent_chars", "line_spacing_exact_pt",
                    "line_spacing_mult", "left_indent_pt", "right_indent_pt", "first_line_indent_pt"):
            if key in ("line_spacing_exact_pt", "line_spacing_mult") and block.get(key, 0) is None:
                continue
            if key in block and (type(block[key]) not in (int, float) or not math.isfinite(block[key]) or abs(block[key]) > 1000):
                raise ValueError("Invalid paragraph measurement")
            if key in block and key not in ("indent_chars", "first_line_indent_pt") and block[key] < 0:
                raise ValueError("Spacing must be nonnegative")
    return {**spec, "blocks": blocks}


def _create_themed_document(spec: Dict[str, Any]):
    theme = spec.get("theme", "official")
    header_text = spec.get("header_text") or spec.get("header")
    footer_text = spec.get("footer_text") or spec.get("footer")
    page_numbering = spec.get("page_numbering", theme == "general")
    latin_font = FONT_TIMES if theme == "official" else None
    if theme == "official":
        doc = RtfDocument(
            margin_top_pt=72.0, margin_bottom_pt=72.0, margin_left_pt=89.86, margin_right_pt=74.27,
            header_text=spec.get("header_text") if spec.get("header_text") is not None else spec.get("header"),
            footer_text=spec.get("footer_text") if spec.get("footer_text") is not None else spec.get("footer"),
            page_numbering=page_numbering, official_typography=True,
            header_distance_twips=850, footer_distance_twips=992,
        )
        style = {
            "theme": theme, "latin_font": latin_font,
            "title_font": FONT_XIAOBIAOSONG, "title_size": 18.0,
            "subtitle_size": 18.0,
            "h1": (FONT_SIMHEI, 16.0), "h2": (FONT_KAITI_GB2312, 16.0), "h3": (FONT_FANGSONG_GB2312, 16.0),
            "body_font": FONT_FANGSONG_GB2312, "body_size": 16.0, "body_indent": 2.0,
            "line_spacing_exact": 28.0, "line_spacing_mult": None,
        }
    elif theme == "business":
        doc = RtfDocument(
            margin_top_pt=72.0, margin_bottom_pt=72.0, margin_left_pt=72.0, margin_right_pt=72.0,
            header_text=header_text, footer_text=footer_text, page_numbering=page_numbering,
        )
        style = {
            "theme": theme, "latin_font": latin_font,
            "title_font": FONT_YAHEI, "title_size": 22.0,
            "h1": (FONT_YAHEI, 16.0), "h2": (FONT_YAHEI, 14.0), "h3": (FONT_YAHEI, 12.0),
            "body_font": FONT_YAHEI, "body_size": 11.0, "body_indent": 0.0,
            "line_spacing_exact": None, "line_spacing_mult": 1.25,
        }
    else:
        doc = RtfDocument(
            margin_top_pt=56.7, margin_bottom_pt=56.7, margin_left_pt=56.7, margin_right_pt=56.7,
            header_text=header_text, footer_text=footer_text, page_numbering=page_numbering,
        )
        style = {
            "theme": theme, "latin_font": latin_font,
            "title_font": FONT_SIMHEI, "title_size": 20.0,
            "h1": (FONT_SIMHEI, 15.0), "h2": (FONT_KAITI, 13.0), "h3": (FONT_SIMSUN, 12.0),
            "body_font": FONT_SIMSUN, "body_size": 12.0, "body_indent": 2.0,
            "line_spacing_exact": None, "line_spacing_mult": 1.2,
        }
    return doc, style


def _apply_page_spec(doc: RtfDocument, spec: Dict[str, Any]) -> None:
    _warn_unknown(doc, spec, {"theme", "header_text", "header", "footer_text", "footer", "page_numbering", "blocks", "page", "color_table"}, "")
    page = spec.get("page", {})
    if not isinstance(page, dict):
        raise ValueError("page must be an object")
    _warn_unknown(doc, page, {"width_pt", "height_pt", "margin_left_pt", "margin_right_pt", "margin_top_pt", "margin_bottom_pt"}, "page.")
    for key, attribute in {
        "width_pt": "page_width_twips", "height_pt": "page_height_twips",
        "margin_left_pt": "margin_left_twips", "margin_right_pt": "margin_right_twips",
        "margin_top_pt": "margin_top_twips", "margin_bottom_pt": "margin_bottom_twips",
    }.items():
        if key in page:
            value = page[key]
            if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 2000:
                raise ValueError("Invalid page measurement")
            setattr(doc, attribute, int(value * 20))
    if (doc.page_width_twips <= doc.margin_left_twips + doc.margin_right_twips
            or doc.page_height_twips <= doc.margin_top_twips + doc.margin_bottom_twips):
        raise ValueError("Page margins leave no printable area")
    colors = spec.get("color_table")
    if colors is not None:
        if not isinstance(colors, list) or len(colors) > 256:
            raise ValueError("color_table must contain at most 256 RGB values")
        normalized = []
        for color in colors:
            if (not isinstance(color, (list, tuple)) or len(color) != 3
                    or any(type(value) is not int or not 0 <= value <= 255 for value in color)):
                raise ValueError("color_table entries must be RGB integer triplets")
            normalized.append(tuple(color))
        doc.color_table = normalized


def _apply_heading_options(paragraph: RtfParagraph, block: dict) -> None:
    for option, attribute in _PARAGRAPH_OPTIONS.items():
        if option in block:
            setattr(paragraph, attribute, block[option])
    if "line_spacing_mult" in block and "line_spacing_exact_pt" not in block:
        paragraph.line_spacing_exact_pt = None


_COLOR_NAMES = {
    "black": 1, "000000": 1,
    "red": 2, "ff0000": 2, "c00000": 2,
    "blue": 3, "0070c0": 3, "0000ff": 3,
    "purple": 4, "7030a0": 4,
    "gray": 5, "grey": 5, "808080": 5,
    "lightgray": 6, "f0f0f0": 6,
}


def _resolve_color_idx(run_spec: dict) -> int:
    if "color_idx" in run_spec:
        return int(run_spec["color_idx"])
    color = run_spec.get("color")
    if isinstance(color, str):
        key = color.strip().lstrip("#").lower()
        return _COLOR_NAMES.get(key, 0)
    return 0


def _resolve_run_font(doc: RtfDocument, name, path: str) -> int:
    if name is not None and not isinstance(name, str):
        raise ValueError("Run font must be a string")
    if name and name.strip().lower() not in FONT_MAP:
        doc.spec_warning_count += 1
        if len(doc.spec_warnings) < 100:
            doc.spec_warnings.append({"code": "unsupported_font_substituted", "path": path, "replacement": "SimSun"})
    return resolve_font_index(name)


_COMPACT_TABLE_VALUE = re.compile(
    r"(?:[A-Za-z]{1,4}[-_]?\d{1,8}|"
    r"[+−\-]?[¥￥$€]?(?:\d{1,3}(?:[,，]\d{3})+|\d+)(?:[.．]\d+)?[%％]?|"
    r"(?:\d{2,4}年)?\d{1,2}月(?:\d{1,2}日)?|"
    r"\d{2,4}[-/.]\d{1,2}(?:[-/.]\d{1,2})?)\Z"
)
_COMPACT_TABLE_BLANKS = frozenset({"", "—", "–", "-", "－"})
_TABLE_CELL_CONTENT_PADDING = 216  # RtfTableRow's \\trgaph108 on both sides.


def _glyph_width(char: str, serif_latin: bool) -> float:
    if char == "\t":
        return 4.0
    if unicodedata.category(char)[0] in "MC":
        return 0.0
    if unicodedata.east_asian_width(char) in "FWA":
        return 1.0
    # Official tables explicitly render ASCII via Times New Roman or a substitute.
    if serif_latin:
        if char.isascii() and char.isdigit():
            return 0.53
        if char in "., ":
            return 0.31
    return 0.62


def _visual_line_width(text: str, serif_latin: bool) -> float:
    """Estimate the widest logical line in em; do not mutate the source text."""
    widths = []
    for line in text.splitlines():
        width = sum(_glyph_width(char, serif_latin) for char in line)
        if serif_latin:
            # Writer/Word can insert spacing between Latin digits and CJK glyphs.
            width += sum(0.20 for left, right in zip(line, line[1:])
                         if (left in "0123456789" and unicodedata.east_asian_width(right) in "WF")
                         or (right in "0123456789" and unicodedata.east_asian_width(left) in "WF"))
        widths.append(width)
    return max(widths, default=0.0)


def _allocate_widths(budget: int, weights: list[float]) -> list[int]:
    """Largest-remainder apportionment preserves every printable twip."""
    total = sum(weights)
    if not total or not budget:
        return [0] * len(weights)
    shares = [budget * weight / total for weight in weights]
    widths = [int(share) for share in shares]
    order = sorted(range(len(shares)), key=lambda index: shares[index] - widths[index], reverse=True)
    for index in order[:budget - sum(widths)]:
        widths[index] += 1
    return widths


def _content_table_widths(rows: list[list], available: int, size_pt: float, has_header: bool,
                          merge_cells: dict, *, serif_latin: bool) -> list[int]:
    """Prioritize compact values, then distribute remaining space to wrap-prone text."""
    columns = len(rows[0])
    em_twips = size_pt * 20
    floor = _TABLE_CELL_CONTENT_PADDING + math.ceil(1.5 * em_twips)
    if available <= floor * columns:
        # An extremely wide table remains printable, with the former equal-grid fallback.
        quotient, extra = divmod(available, columns)
        return [quotient + (index < extra) for index in range(columns)]
    header_width = [0.0] * columns
    body_width = [0.0] * columns
    compact = [True] * columns
    for row_index, row in enumerate(rows):
        for col_index, value in enumerate(row):
            horizontal, vertical = merge_cells.get((row_index, col_index), (None, None))
            if horizontal == "continue" or vertical == "continue":
                continue
            if horizontal == "first":
                # The anchor spans multiple physical columns; its title should not widen just one.
                continue
            cell = value.strip()
            if cell in _COMPACT_TABLE_BLANKS:
                continue
            visual_width = _visual_line_width(cell, serif_latin)
            if has_header and row_index == 0:
                header_width[col_index] = visual_width
            else:
                body_width[col_index] = max(body_width[col_index], visual_width)
                compact[col_index] &= bool(_COMPACT_TABLE_VALUE.fullmatch(cell))

    remainder = available - floor * columns
    short_goals = []
    for hwidth, bwidth, is_compact in zip(header_width, body_width, compact):
        # Headers may wrap, so a long label does not consume the amount/date column.
        protected = max(min(hwidth, 3.0), min(bwidth * 1.05, 24.0)) if is_compact and bwidth else 0.0
        short_goals.append(max(0, _TABLE_CELL_CONTENT_PADDING + math.ceil(protected * em_twips) - floor))
    short_budget = min(remainder, sum(short_goals))
    reserved = (short_goals if short_budget == sum(short_goals)
                else _allocate_widths(short_budget, short_goals))
    remainder -= short_budget
    narrative = [min(18.0, max(hwidth, bwidth)) if not scalar else 0.0
                 for hwidth, bwidth, scalar in zip(header_width, body_width, compact)]
    # Give narrative/status columns a modest soft floor after the protected
    # values, rather than leaving short labels as one-glyph vertical strips.
    prose_goals = [max(0, _TABLE_CELL_CONTENT_PADDING + math.ceil(min(2.35, width) * em_twips) - floor)
                   for width in narrative]
    prose_budget = min(remainder, sum(prose_goals))
    prose = prose_goals if prose_budget == sum(prose_goals) else _allocate_widths(prose_budget, prose_goals)
    remainder -= prose_budget
    weights = narrative if any(narrative) else [
        max(1.0, min(18.0, max(hwidth, bwidth))) for hwidth, bwidth in zip(header_width, body_width)
    ]
    flex = _allocate_widths(remainder, weights)
    return [floor + minimum + text + extra for minimum, text, extra in zip(reserved, prose, flex)]


def _append_table_block(doc: RtfDocument, block: dict, style: dict) -> None:
    theme = style["theme"]
    latin_font = style["latin_font"]
    rows_data = block.get("rows", [])
    explicit_headers = "header_rows" in block
    header_rows = set(block.get("header_rows", []))
    has_header = bool(header_rows) if explicit_headers else bool(block.get("header", True))
    cell_styles = block.get("cell_styles")
    col_widths = block.get("col_widths")
    table = RtfTable()
    num_cols = max(len(r) for r in rows_data) if rows_data else 1
    available_width = doc.page_width_twips - doc.margin_left_twips - doc.margin_right_twips
    default_cell_w = available_width // num_cols
    if default_cell_w < 1:
        raise ValueError("Too many table columns for the printable width")
    if col_widths and (len(col_widths) != num_cols or any(type(w) not in (int, float) or not math.isfinite(w) or w < 0.05 for w in col_widths)
                       or sum(int(w * 20) for w in col_widths) > available_width):
        raise ValueError("Column widths must fit the page and match the table")
    col_alignments = block.get("col_alignments", ["left"] * num_cols)
    if (not isinstance(col_alignments, list) or len(col_alignments) != num_cols
            or any(a not in ("left", "center", "right", "justify") for a in col_alignments)):
        raise ValueError("col_alignments must match columns and use supported paragraph alignments")
    border_mode = block.get("borders", "all")
    if type(border_mode) is bool:
        border_mode = "all" if border_mode else "none"
    if border_mode not in ("all", "none", "outer"):
        raise ValueError("borders must be all, none or outer")
    border_width = block.get("border_width_pt", 0.5)
    if type(border_width) not in (int, float) or not math.isfinite(border_width) or not 0.05 <= border_width <= 12:
        raise ValueError("border_width_pt must be finite and between 0.05 and 12")
    merge_cells = normalized_merges(rows_data, block.get("merges", []), has_header and block.get("repeat_header", True))
    widths = ([int(width * 20) for width in col_widths] if col_widths else _content_table_widths(
        rows_data, available_width, style["body_size"] if theme == "official" else 10.5, has_header, merge_cells,
        serif_latin=theme == "official",
    ))
    for r_idx, row_values in enumerate(rows_data):
        is_hdr = r_idx in header_rows if explicit_headers else has_header and r_idx == 0
        repeat_header = block.get("repeat_header", True)
        row = RtfTableRow(is_header=is_hdr if explicit_headers else is_hdr and repeat_header,
                          keep_with_next=is_hdr,
                          keep_together=block.get("row_keep_together", True if theme == "official" else is_hdr))
        for c_idx, val in enumerate(row_values):
            c_width = widths[c_idx]
            edges = True if border_mode == "all" else []
            if border_mode == "outer":
                edges = (["top"] if r_idx == 0 else []) + (["bottom"] if r_idx == len(rows_data) - 1 else [])
                edges += (["left"] if c_idx == 0 else []) + (["right"] if c_idx == num_cols - 1 else [])
            merge = merge_cells.get((r_idx, c_idx))
            cell_style = cell_styles[r_idx][c_idx] if cell_styles is not None else {}
            background = cell_style.get("bg_color_idx", 6 if is_hdr and theme != "official" else 0)
            color_count = len(doc.color_table) if doc.color_table is not None else 6
            if type(background) is not int or not 0 <= background <= color_count:
                raise ValueError("Table shading references an unavailable color table entry")
            cell = RtfTableCell(
                width_twips=c_width, borders=edges, border_width_pt=border_width,
                hmerge=merge[0] if merge else None, vmerge=merge[1] if merge else None,
                bg_color_idx=background, valign="center",
            )
            if "paragraphs" in cell_style:
                for paragraph_spec in cell_style["paragraphs"]:
                    paragraph = RtfParagraph(
                        align=paragraph_spec.get("align", "left"), first_line_indent_chars=0,
                        line_spacing_exact_pt=style.get("table_line_spacing_exact", style["line_spacing_exact"]),
                        widow_control=None,
                    )
                    for run_spec in paragraph_spec.get("runs", []):
                        color_index = run_spec.get('color_idx', 0)
                        color_count = len(doc.color_table) if doc.color_table is not None else 6
                        if not 0 <= color_index <= color_count:
                            raise ValueError("Table text references an unavailable color table entry")
                        paragraph.add_run(RtfRun(
                            run_spec["text"], font=style["body_font"],
                            size_pt=run_spec.get("size_pt", 12.0),
                            bold=run_spec.get("bold", False), color_idx=color_index,
                            latin_font=latin_font,
                        ))
                    cell.paragraphs.append(paragraph)
            elif theme == "official":
                paragraph = RtfParagraph(align="center" if is_hdr else col_alignments[c_idx], first_line_indent_chars=0,
                                         line_spacing_exact_pt=style.get("table_line_spacing_exact", style["line_spacing_exact"]),
                                         widow_control=None)
                paragraph.add_text(val, font=style["body_font"], size_pt=style["body_size"], bold=is_hdr, latin_font=latin_font)
                cell.paragraphs.append(paragraph)
            else:
                cell.add_text(val, font=FONT_SIMHEI if is_hdr else FONT_SIMSUN, size_pt=10.5,
                              align="center" if is_hdr else col_alignments[c_idx], bold=is_hdr)
            row.add_cell(cell)
        table.add_row(row)
    doc.add_table(table)


def _needs_title_gap(previous_type: str | None, block_type: str, first_element: object) -> bool:
    """Separate the title group from content, using any existing blank paragraph."""
    if previous_type not in ("title", "subtitle") or block_type in ("title", "subtitle", "page_break"):
        return False
    if isinstance(first_element, RtfParagraph):
        return not first_element.page_break_before and any(run.text.strip() for run in first_element.runs)
    return True


def _title_gap(style: dict) -> RtfParagraph:
    p = RtfParagraph(align="left", first_line_indent_chars=0.0, line_spacing_exact_pt=style["line_spacing_exact"],
                     line_spacing_mult=style["line_spacing_mult"], widow_control=None)
    p.add_text("", font=style["body_font"], size_pt=style["body_size"], latin_font=style["latin_font"])
    return p


def _append_block(doc: RtfDocument, block_index: int, block: dict, style: dict, *, named_roles: bool) -> None:
    theme = style["theme"]
    latin_font = style["latin_font"]
    b_type = block.get("type", "paragraph")
    if b_type == "title":
        p = RtfParagraph(
            align="center", space_before_pt=0.0 if theme == "official" else 14.0,
            space_after_pt=0.0 if theme == "official" else 12.0,
            first_line_indent_chars=0.0, keep_with_next=True,
            line_spacing_exact_pt=style["line_spacing_exact"], widow_control=None if theme == "official" else True,
            style_id=TITLE_STYLE_ID if named_roles else None,
        )
        _apply_heading_options(p, block)
        p.add_text(block.get("text", ""), font=style["title_font"], size_pt=style["title_size"],
                   bold=theme != "official", latin_font=latin_font)
        doc.add_paragraph(p)
    elif b_type == "subtitle":
        p = RtfParagraph(
            align="center", space_before_pt=0.0, space_after_pt=0.0 if theme == "official" else 12.0,
            first_line_indent_chars=0.0, keep_with_next=True,
            line_spacing_exact_pt=style["line_spacing_exact"], widow_control=None if theme == "official" else True,
            style_id=SUBTITLE_STYLE_ID if named_roles else None,
        )
        _apply_heading_options(p, block)
        p.add_text(block.get("text", ""), font=FONT_XIAOBIAOSONG if theme == "official" else FONT_KAITI,
                   size_pt=style["subtitle_size"] if theme == "official" else 16.0, bold=False, latin_font=latin_font)
        doc.add_paragraph(p)
    elif b_type == "heading":
        level = int(block.get("level", 1))
        text = block.get("text", "")
        if theme == "official":
            font, size = {1: style["h1"], 2: style["h2"], 3: style["h3"]}.get(level, (style["body_font"], style["body_size"]))
            p = RtfParagraph(align="left", first_line_indent_chars=0, line_spacing_exact_pt=style["line_spacing_exact"],
                             keep_with_next=True, widow_control=None)
            p.add_text(text, font=font, size_pt=size, bold=False, latin_font=latin_font)
        else:
            spec_by_level = {1: (10.0, 4.0, style["h1"]), 2: (8.0, 3.0, style["h2"])}
            before, after, (font, size) = spec_by_level.get(level, (6.0, 2.0, style["h3"]))
            p = RtfParagraph(align="left", space_before_pt=before, space_after_pt=after, first_line_indent_chars=0.0, keep_with_next=True)
            p.add_text(text, font=font, size_pt=size, bold=True)
        p.outline_level = level - 1
        if named_roles:
            p.style_id = level
        _apply_heading_options(p, block)
        doc.add_paragraph(p)
    elif b_type == "paragraph":
        p = RtfParagraph(
            align=block.get("align", "justify"),
            space_before_pt=block.get("space_before_pt", 0.0),
            space_after_pt=block.get("space_after_pt", 0.0 if theme == "official" else 4.0),
            first_line_indent_chars=block.get("indent_chars", style["body_indent"]),
            line_spacing_exact_pt=block.get("line_spacing_exact_pt", None if "line_spacing_mult" in block else style["line_spacing_exact"]),
            line_spacing_mult=block.get("line_spacing_mult", style["line_spacing_mult"]),
            widow_control=block.get("widow_control", None if theme == "official" else True),
            keep_with_next=block.get("keep_with_next", False), keep_together=block.get("keep_together", False),
            page_break_before=block.get("page_break_before", False), left_indent_pt=block.get("left_indent_pt", 0),
            right_indent_pt=block.get("right_indent_pt", 0), first_line_indent_pt=block.get("first_line_indent_pt"),
            tabs_pt=block.get("tabs_pt", []), character_indent=theme == "official",
        )
        runs_data = block.get("runs")
        if runs_data and isinstance(runs_data, list):
            for run_index, r in enumerate(runs_data):
                color_index = _resolve_color_idx(r)
                color_count = len(doc.color_table) if doc.color_table is not None else 6
                if not 0 <= color_index <= color_count:
                    raise ValueError('Paragraph run references an unavailable color table entry')
                p.add_text(
                    r.get("text", ""),
                    font=_resolve_run_font(doc, r.get("font"), f"blocks[{block_index}].runs[{run_index}].font"),
                    size_pt=r.get("size_pt", style["body_size"]),
                    bold=bool(r.get("bold", False)), italic=bool(r.get("italic", False)),
                    underline=bool(r.get("underline", False)), color_idx=color_index,
                    latin_font=latin_font if not r.get("font") else None,
                )
        else:
            p.add_text(block.get("text", ""), font=style["body_font"], size_pt=style["body_size"], latin_font=latin_font)
        doc.add_paragraph(p)
    elif b_type == "list":
        ordered = bool(block.get("ordered", False))
        for idx, item_text in enumerate(block.get("items", []), start=block.get("start", 1)):
            p = RtfParagraph(
                align="left", space_before_pt=0.0 if theme == "official" else 1.0, space_after_pt=0.0 if theme == "official" else 2.0,
                first_line_indent_chars=0.0, left_indent_pt=36.0 if theme == "official" else 18.0,
                first_line_indent_pt=-18.0 if theme == "official" else None, tabs_pt=[36.0] if theme == "official" else [],
                line_spacing_exact_pt=style["line_spacing_exact"] if theme == "official" else None,
                line_spacing_mult=None if theme == "official" else 1.2, widow_control=None if theme == "official" else True,
            )
            prefix = f"{idx}. " if ordered else "• "
            p.add_text(prefix, font=style["body_font"], size_pt=style["body_size"], bold=ordered and theme != "official", latin_font=latin_font)
            p.add_text(str(item_text), font=style["body_font"], size_pt=style["body_size"], latin_font=latin_font)
            doc.add_paragraph(p)
    elif b_type == "table":
        _append_table_block(doc, block, style)
    elif b_type == "callout":
        official = theme == "official"
        p = RtfParagraph(align="left", space_before_pt=0.0 if official else 4.0, space_after_pt=0.0 if official else 4.0,
                         first_line_indent_chars=0.0, left_indent_pt=14.0, right_indent_pt=14.0,
                         line_spacing_exact_pt=style["line_spacing_exact"] if official else None,
                         line_spacing_mult=None if official else 1.2)
        p.add_text(block.get("text", ""), font=FONT_KAITI, size_pt=11.0, italic=True)
        doc.add_paragraph(p)
    elif b_type in {"signature", "date"}:
        p = RtfParagraph(
            align="right",
            space_before_pt=0.0,
            first_line_indent_chars=0.0,
            line_spacing_exact_pt=style["line_spacing_exact"],
            line_spacing_mult=None if style["line_spacing_exact"] is not None else style["line_spacing_mult"],
        )
        _apply_heading_options(p, block)
        p.add_text(block.get("text", ""), font=style["body_font"], size_pt=style["body_size"], latin_font=latin_font)
        doc.add_paragraph(p)
    elif b_type == "page_break":
        doc.add_page_break()


_CJK_TEXT_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3000-\u303f\uff00-\uffef]")
_JSON_KV_RE = re.compile(r'[{,]\s*"[^"\n]*"\s*:')
_INCH_FOLLOWERS = frozenset(" \t,，。；;：:、)）]】×xX*")


def normalize_chinese_double_quotes(segments: list[str]) -> list[str]:
    """Convert paired ASCII double quotes to Chinese curly quotes across contiguous text segments."""
    full = "".join(segments)
    if '"' not in full or _JSON_KV_RE.search(full):
        return list(segments)
    pairs = []
    open_idx = None
    for index, char in enumerate(full):
        if char != '"':
            continue
        if index > 0 and full[index - 1] == "\\":
            return list(segments)
        if open_idx is None:
            if index > 0 and full[index - 1] == "=":
                return list(segments)
            if (index > 0 and full[index - 1].isascii() and full[index - 1].isdigit()
                    and (index + 1 == len(full) or full[index + 1] in _INCH_FOLLOWERS)):
                continue
            open_idx = index
        else:
            if index == open_idx + 1:
                return list(segments)
            pairs.append((open_idx, index))
            open_idx = None
    if open_idx is not None or not pairs:
        return list(segments)
    chars = list(full)
    for start, end in pairs:
        chars[start] = "\u201c"
        chars[end] = "\u201d"
    converted = "".join(chars)
    result = []
    offset = 0
    for segment in segments:
        finish = offset + len(segment)
        result.append(converted[offset:finish])
        offset = finish
    return result


def normalize_chinese_double_quotes_text(text: str) -> str:
    """Convert paired ASCII double quotes to Chinese curly quotes in a single string."""
    return normalize_chinese_double_quotes([text])[0]


def _normalize_runs_quotes(runs: list[dict]) -> None:
    group = []

    def flush():
        if not group:
            return
        converted = normalize_chinese_double_quotes([runs[idx]["text"] for idx in group])
        for idx, value in zip(group, converted):
            runs[idx]["text"] = value
        group.clear()

    for index, run in enumerate(runs):
        if isinstance(run, dict) and isinstance(run.get("text"), str) and "field" not in run and not run.get("tab"):
            group.append(index)
        else:
            flush()
    flush()


def _spec_has_cjk(spec: Dict[str, Any]) -> bool:
    for key in ("header_text", "header", "footer_text", "footer"):
        value = spec.get(key)
        if isinstance(value, str) and _CJK_TEXT_RE.search(value):
            return True
    for block in spec.get("blocks", []):
        b_type = block.get("type")
        if b_type in {"title", "subtitle", "heading", "callout", "signature", "date"}:
            text = block.get("text")
            if isinstance(text, str) and _CJK_TEXT_RE.search(text):
                return True
        elif b_type == "paragraph":
            if isinstance(block.get("text"), str) and _CJK_TEXT_RE.search(block["text"]):
                return True
            if isinstance(block.get("runs"), list) and any(
                isinstance(run.get("text"), str) and _CJK_TEXT_RE.search(run["text"])
                for run in block["runs"]
            ):
                return True
        elif b_type == "list":
            if any(isinstance(item, str) and _CJK_TEXT_RE.search(item) for item in block.get("items", [])):
                return True
        elif b_type == "table":
            for row in block.get("rows", []):
                if any(isinstance(cell, str) and _CJK_TEXT_RE.search(cell) for cell in row):
                    return True
    return False


def _normalize_spec_quotes(spec: Dict[str, Any]) -> Dict[str, Any]:
    if not _spec_has_cjk(spec):
        return spec
    normalized = copy.deepcopy(spec)
    for key in ("header_text", "header", "footer_text", "footer"):
        if isinstance(normalized.get(key), str):
            normalized[key] = normalize_chinese_double_quotes_text(normalized[key])
    for block in normalized.get("blocks", []):
        b_type = block.get("type")
        if b_type in {"title", "subtitle", "heading", "callout", "signature", "date"}:
            if isinstance(block.get("text"), str):
                block["text"] = normalize_chinese_double_quotes_text(block["text"])
        elif b_type == "paragraph":
            if isinstance(block.get("text"), str):
                block["text"] = normalize_chinese_double_quotes_text(block["text"])
            elif isinstance(block.get("runs"), list):
                _normalize_runs_quotes(block["runs"])
        elif b_type == "list" and isinstance(block.get("items"), list):
            block["items"] = [
                normalize_chinese_double_quotes_text(item) if isinstance(item, str) else item
                for item in block["items"]
            ]
        elif b_type == "table" and isinstance(block.get("rows"), list):
            for row in block["rows"]:
                for idx, cell in enumerate(row):
                    if isinstance(cell, str):
                        row[idx] = normalize_chinese_double_quotes_text(cell)
    return normalized


def _official_signoff_can_stay_together(doc: RtfDocument, signature: dict, date: dict) -> bool:
    if signature["type"] != "signature" or date["type"] != "date":
        return False
    if signature.get("keep_with_next") is False or any(part.get("page_break_before") for part in (signature, date)):
        return False
    available = doc.page_width_twips - doc.margin_left_twips - doc.margin_right_twips
    for part in (signature, date):
        text = part.get("text", "")
        if not text.strip() or any(char in text for char in "\t\r\n\v\f") or len(text.splitlines()) != 1:
            return False
        indent = sum(max(0, part.get(key, 0)) for key in ("left_indent_pt", "right_indent_pt", "first_line_indent_pt"))
        if "first_line_indent_pt" not in part:
            indent += max(0, part.get("indent_chars", 0)) * 16
        if _visual_line_width(text, True) * 320 + indent * 20 + 216 > available:
            return False
    return True


def build_document_from_spec(spec: Dict[str, Any], *, normalize_quotes: bool = True,
                             named_roles: bool = True) -> RtfDocument:
    """Build an RtfDocument instance from a declarative document specification."""
    spec = _validate_spec(spec)
    if normalize_quotes:
        spec = _normalize_spec_quotes(spec)
    doc, style = _create_themed_document(spec)
    _apply_page_spec(doc, spec)
    blocks = spec["blocks"]
    previous_type = None
    for block_index, block in enumerate(blocks):
        _warn_unknown(doc, block, _BLOCK_OPTIONS[block["type"]], f"blocks[{block_index}].")
        block_style = style
        if style["theme"] == "official":
            if block["type"] == "table" and block_index == len(blocks) - 3:
                if _official_signoff_can_stay_together(doc, *blocks[-2:]):
                    block_style = {**style, "table_line_spacing_exact": 25.0}
            if block["type"] == "signature" and block_index + 1 < len(blocks):
                if _official_signoff_can_stay_together(doc, block, blocks[block_index + 1]):
                    block = {**block, "keep_with_next": True}
        element_index = len(doc.elements)
        _append_block(doc, block_index, block, block_style, named_roles=named_roles)
        if len(doc.elements) == element_index:
            continue
        if _needs_title_gap(previous_type, block["type"], doc.elements[element_index]):
            doc.elements.insert(element_index, _title_gap(style))
        previous_type = block["type"]
    return doc
