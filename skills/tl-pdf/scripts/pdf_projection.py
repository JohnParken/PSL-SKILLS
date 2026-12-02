"""Bounded, content-first projection of one pdfplumber page."""

from __future__ import annotations

import json
import math
import re
import unicodedata
from bisect import bisect_left
from statistics import median
from typing import Any, Iterable

from pdfplumber.table import merge_edges
from pdfplumber.utils import extract_text, extract_words

from pdf_paging import AlignedRows, ProjectedRows
from pdf_table_details import add_table_details


MAX_PAGE_DIMENSION = 20_000
MAX_PAGE_CHARACTERS = 100_000
MAX_PAGE_IMAGES = 1_000
MAX_PAGE_DRAW_OBJECTS = 1_200
MAX_PAGE_EDGES = 4_000
MAX_AXIS_EDGES = 128
MAX_CURVE_POINTS = 3_000
MAX_TABLES = 50
MAX_TABLE_ROWS = 200
MAX_TABLE_COLUMNS = 50
MAX_TABLE_CELLS = 800
MAX_TABLE_ROW_UTF8_BYTES = 1_800
MAX_OUTPUT_CHARACTERS = 100_000
MAX_ALIGNED_LINES = 2_000

_ALIGNED_NUMBER = re.compile(r"[−+\-(（]?[¥￥$€£]?[0-9０-９]+(?:[,，.．][0-9０-９]+)*[%％]?[)）]?")
_TOTAL_LABEL = re.compile(r"合计|总计|小计|總計|總數|小計|total|subtotal", re.IGNORECASE)

_TABLE_SETTINGS = {
    "vertical_strategy": "lines",
    "horizontal_strategy": "lines",
    "snap_tolerance": 3,
    "join_tolerance": 3,
    "intersection_tolerance": 3,
    "edge_min_length": 8,
}
_WORD_SETTINGS = {"x_tolerance": 2, "y_tolerance": 3, "keep_blank_chars": False, "use_text_flow": False}

BBox = tuple[float, float, float, float]
TableRows = list[list[str | None]]


def project_page(page: Any) -> tuple[list[Any], list[str]]:
    """Return visible page text and ruled tables with stable issue codes.

    The input is one ``pdfplumber.Page``. Coordinates and all extraction are
    restricted to its CropBox when available. Parser and extraction errors are
    allowed to propagate to the caller for its normal error handling.
    """
    blocks, issues, _ = project_page_with_metadata(page)
    return blocks, issues


def project_page_with_metadata(
    page: Any, *, separate_footer: bool = False, details: bool = False
) -> tuple[list[Any], list[str], str | None]:
    """Project the page, optionally separating a clear centered numeric footer."""
    issues: set[str] = set()
    page_bbox = _read_bbox(getattr(page, "bbox", None))
    if page_bbox is None or not _safe_bbox(page_bbox):
        return [], ["page_limit"], None

    crop_bbox = _read_bbox(getattr(page, "cropbox", None)) or page_bbox
    visible_bbox = _intersection(page_bbox, crop_bbox)
    if visible_bbox is None or not _safe_bbox(visible_bbox):
        return [], ["page_limit"], None

    visible_page = page.crop(visible_bbox, strict=False)
    width = visible_bbox[2] - visible_bbox[0]
    height = visible_bbox[3] - visible_bbox[1]
    if width <= 0 or height <= 0 or max(width, height) > MAX_PAGE_DIMENSION:
        return [], ["page_limit"], None

    chars = visible_page.chars
    if len(chars) > MAX_PAGE_CHARACTERS:
        return [], ["page_limit"], None
    for char in chars:
        if not _safe_object_bbox(char, visible_bbox):
            return [], ["page_limit"], None

    images = visible_page.images
    if images:
        issues.add("images_unread")
        if len(images) > MAX_PAGE_IMAGES:
            issues.add("image_limit")
        else:
            for image in images:
                if not _safe_object_bbox(image, visible_bbox):
                    issues.add("image_limit")
                    break

    lines = visible_page.lines
    rects = visible_page.rects
    curves = visible_page.curves
    if len(lines) + len(rects) + len(curves) > MAX_PAGE_DRAW_OBJECTS:
        issues.add("table_limit")
        table_scan_safe = False
    else:
        table_scan_safe = _safe_drawing_geometry(
            lines, rects, curves, visible_bbox
        )
        if not table_scan_safe:
            issues.add("table_limit")

    if table_scan_safe:
        edge_estimate = len(lines) + 4 * len(rects)
        for curve in curves:
            points = curve.get("pts", ())
            if not isinstance(points, (list, tuple)) or len(points) > MAX_CURVE_POINTS:
                table_scan_safe = False
                break
            edge_estimate += max(0, len(points) - 1)
            if edge_estimate > MAX_PAGE_EDGES:
                table_scan_safe = False
                break
        if not table_scan_safe:
            issues.add("table_limit")

    if table_scan_safe:
        edges = visible_page.edges
        if len(edges) > MAX_PAGE_EDGES:
            table_scan_safe = False
            issues.add("table_limit")
        else:
            for edge in edges:
                if not _safe_object_bbox(edge, visible_bbox):
                    table_scan_safe = False
                    break
            if table_scan_safe:
                vertical_edges, horizontal_edges = _merged_axis_counts(edges)
            else:
                vertical_edges = horizontal_edges = MAX_AXIS_EDGES + 1
            if max(vertical_edges, horizontal_edges) > MAX_AXIS_EDGES:
                table_scan_safe = False
                issues.add("table_limit")

    deduped_page = visible_page.dedupe_chars(tolerance=1, extra_attrs=())
    accepted_tables: list[tuple[BBox, TableRows]] = []
    consumed: set[int] = set()
    if table_scan_safe:
        accepted_tables, consumed = _project_tables(deduped_page, visible_bbox, issues)

    if consumed:
        remaining = [char for index, char in enumerate(deduped_page.chars) if index not in consumed]
        words = extract_words(remaining, **_WORD_SETTINGS)
    else:
        words = deduped_page.extract_words(**_WORD_SETTINGS)
    normalized_words: list[dict[str, Any]] = []
    for word in words:
        bbox = _read_bbox(
            (word.get("x0"), word.get("top"), word.get("x1"), word.get("bottom"))
        )
        if bbox is None or not _inside_or_touching(bbox, visible_bbox):
            continue
        text = _clean_text(word.get("text", ""), issues)
        if not text:
            continue
        normalized_words.append({"text": text, "bbox": bbox})

    text_lines = _group_words_into_lines(normalized_words)
    ruled_boxes = [bbox for bbox, _ in accepted_tables]
    if table_scan_safe:
        inferred, used_lines = _project_aligned_tables(text_lines, ruled_boxes, issues)
        accepted_tables.extend(inferred)
        text_lines = [line for index, line in enumerate(text_lines) if index not in used_lines]
    table_boxes = [bbox for bbox, _ in accepted_tables]
    footer = None
    if separate_footer and table_boxes and text_lines:
        footer = _centered_numeric_footer(text_lines, table_boxes, visible_bbox)
        if footer is not None:
            text_lines.pop()
    if details:
        add_table_details(accepted_tables, text_lines, visible_bbox, _line_text, _aligned_cells, issues)

    residual_drawings = _residual_drawing_count(lines, rects, curves, ruled_boxes)
    has_text = bool(normalized_words)
    has_vector_graphic = _has_recognizable_vector_graphic(
        lines, rects, curves, ruled_boxes, residual_drawings, has_text
    )
    if has_vector_graphic:
        issues.add("graphics_unread")

    blocks = _order_page_regions(text_lines, accepted_tables, width)
    if len(json.dumps(blocks, ensure_ascii=False, separators=(",", ":"))) > MAX_OUTPUT_CHARACTERS:
        issues.add("page_limit")
        return [], sorted(issues), None
    return blocks, sorted(issues), footer


def _order_page_regions(lines, tables, width):
    """Read columns in prose regions to either side vertically of table bands."""
    bands = []
    for bbox, rows in sorted(tables, key=lambda item: (item[0][1], item[0][0])):
        if bands and bbox[1] < bands[-1][1]:
            top, end, members = bands[-1]
            bands[-1] = (top, max(end, bbox[3]), [*members, (bbox, rows)])
        else:
            bands.append((bbox[1], bbox[3], [(bbox, rows)]))
    regions = []
    tops = [line['top'] for line in lines]
    cursor = 0
    for top, bottom, members in bands:
        start = bisect_left(tops, top, lo=cursor)
        stop = bisect_left(tops, bottom, lo=start)
        prose = _prose_region(lines[cursor:start], width)
        regions.append((prose, len(prose) < 2))
        inner = [(line['top'], line['x0'], _line_text(line['words'])) for line in lines[start:stop]]
        inner.extend((bbox[1], bbox[0], rows) for bbox, rows in members)
        regions.append((list(_interleaved_region(inner)), True))
        cursor = stop
    prose = _prose_region(lines[cursor:], width)
    regions.append((prose, len(prose) < 2))
    blocks = []
    previous_joinable = False
    for region, joinable in regions:
        if not region:
            continue
        if joinable and previous_joinable and blocks and isinstance(blocks[-1], str) and isinstance(region[0], str):
            blocks[-1] += '\n' + region[0]
            region = region[1:]
        blocks.extend(region)
        previous_joinable = joinable
    return blocks


def _prose_region(lines, width):
    split = _safe_column_split(lines, width)
    if split is None:
        text = '\n'.join(filter(None, (_line_text(line['words']) for line in lines)))
        return [text] if text else []
    sides = [[], []]
    for line in lines:
        words = [[], []]
        for word in line['words']:
            words[int(_word_center_x(word) >= split)].append(word)
        for side, group in zip(sides, words):
            text = _line_text(group)
            if text:
                side.append(text)
    return ['\n'.join(side) for side in sides if side]


def _interleaved_region(items):
    prose = []
    for _, _, item in sorted(items, key=lambda value: (value[0], value[1], isinstance(value[2], str))):
        if isinstance(item, str):
            if item:
                prose.append(item)
        else:
            if prose:
                yield '\n'.join(prose)
                prose.clear()
            yield item
    if prose:
        yield '\n'.join(prose)


def _aligned_cells(line: dict[str, Any]) -> list[tuple[float, float, str]]:
    min_gap = max(10.0, line['height'] * 1.05)
    segments: list[list[dict[str, Any]]] = [[]]
    for word in line['words']:
        if segments[-1] and word['bbox'][0] - segments[-1][-1]['bbox'][2] >= min_gap:
            segments.append([])
        segments[-1].append(word)
    if not 2 <= len(segments) <= 8:
        return []
    return [(segment[0]['bbox'][0], max(word['bbox'][2] for word in segment), _line_text(segment))
            for segment in segments]


def _numeric_columns(cells: list[tuple[float, float, str]]) -> set[int]:
    return {index for index, (_, _, text) in enumerate(cells) if index and _ALIGNED_NUMBER.fullmatch(text)}


def _neighboring_rows(first: dict[str, Any], second: dict[str, Any]) -> bool:
    return second['top'] - first['bottom'] <= max(10.0, 1.45 * min(first['height'], second['height']))


def _column_edges(anchor: list[tuple[float, float, str]], cells: list[tuple[float, float, str]]) -> list[int]:
    # Keep columns that consistently align by their left or right edge.
    return [(1 if abs(left - other_left) <= 3 else 0) | (2 if abs(right - other_right) <= 3 else 0)
            for (left, right, _), (other_left, other_right, _) in zip(anchor, cells)]


def _project_aligned_tables(text_lines, ruled_boxes, issues):
    """Recognize adjacent, aligned numeric rows without claiming ambiguous prose."""
    if len(text_lines) > MAX_ALIGNED_LINES:
        issues.add('table_limit')
        return [], set()

    cells = [_aligned_cells(line) for line in text_lines]
    tables = []
    claimed = set()
    start = 0
    while start < len(cells) - 2:
        anchor = cells[start]
        common_numeric = _numeric_columns(anchor)
        if not common_numeric:
            start += 1
            continue
        alignment = [1, *([3] * (len(anchor) - 1))]
        end = start + 1
        while end < len(cells) and len(cells[end]) == len(anchor):
            new_numeric = common_numeric & _numeric_columns(cells[end])
            edges = _column_edges(anchor, cells[end])
            # Indented line items may share the same column, provided that at
            # least two independent numeric columns anchor the rows.
            if len(new_numeric) >= 2 and abs(anchor[0][0] - cells[end][0][0]) <= 24:
                edges[0] |= 1
            new_alignment = [old & new for old, new in zip(alignment, edges)]
            if not new_numeric or not all(new_alignment):
                break
            previous, current = text_lines[end - 1], text_lines[end]
            if not _neighboring_rows(previous, current):
                if (end - start >= 2 and _TOTAL_LABEL.fullmatch(cells[end][0][2])
                        and current['top'] - previous['bottom'] <= 2.5 * min(previous['height'], current['height'])):
                    end += 1
                break
            common_numeric, alignment = new_numeric, new_alignment
            end += 1
        if end - start < 3:
            start += 1
            continue

        header = start - 1
        if (header >= 0 and header not in claimed and len(cells[header]) == len(anchor)
                and not _numeric_columns(cells[header]) and _neighboring_rows(text_lines[header], text_lines[start])
                and all(_column_edges(anchor, cells[header]))):
            start = header
        region = text_lines[start:end]
        bbox = (min(line['x0'] for line in region), region[0]['top'],
                max(line['x1'] for line in region), max(line['bottom'] for line in region))
        count = end - start
        if len(tables) >= MAX_TABLES - len(ruled_boxes) or count > MAX_TABLE_ROWS or count * len(anchor) > MAX_TABLE_CELLS:
            issues.add('table_limit')
        elif not any(_intersection(bbox, ruled) for ruled in ruled_boxes):
            rows = AlignedRows([[text for _, _, text in row] for row in cells[start:end]])
            if any(len(json.dumps(row, ensure_ascii=False, separators=(',', ':')).encode('utf-8'))
                   > MAX_TABLE_ROW_UTF8_BYTES for row in rows):
                issues.add('table_limit')
            else:
                rows.column_spans = _aligned_column_spans(cells[start:end])
                tables.append((bbox, rows))
                claimed.update(range(start, end))
        start = end
    return tables, claimed


def _aligned_column_spans(cells):
    spans = [(min(item[0] for item in column), max(item[1] for item in column)) for column in zip(*cells)]
    if any(first[1] >= last[0] for first, last in zip(spans, spans[1:])):
        return ()
    borders = [spans[0][0] - 6, *((left[1] + right[0]) / 2 for left, right in zip(spans, spans[1:])), spans[-1][1] + 6]
    return tuple(zip(borders, borders[1:]))


def _centered_numeric_footer(
    text_lines: list[dict[str, Any]], table_boxes: list[BBox], page_bbox: BBox
) -> str | None:
    line = text_lines[-1]
    if len(line["words"]) != 1:
        return None
    text = line["words"][0]["text"]
    if re.fullmatch(r"[0-9]{1,4}", text) is None:
        return None
    px0, ptop, px1, pbottom = page_bbox
    if line["top"] < pbottom - 0.12 * (pbottom - ptop):
        return None
    if abs((line["x0"] + line["x1"]) - (px0 + px1)) > 0.06 * (px1 - px0):
        return None
    previous_bottom = max((item["bottom"] for item in text_lines[:-1]), default=ptop)
    content_bottom = max(previous_bottom, max(box[3] for box in table_boxes))
    if line["top"] - content_bottom < max(10, line["height"]):
        return None
    return text


def _read_bbox(value: Any) -> tuple[float, float, float, float] | None:
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    try:
        bbox = tuple(float(part) for part in value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not all(math.isfinite(part) for part in bbox):
        return None
    return bbox  # type: ignore[return-value]


def _safe_bbox(bbox: tuple[float, float, float, float]) -> bool:
    x0, top, x1, bottom = bbox
    return (
        x1 > x0
        and bottom > top
        and max(abs(x0), abs(top), abs(x1), abs(bottom)) <= MAX_PAGE_DIMENSION * 2
        and (x1 - x0) <= MAX_PAGE_DIMENSION
        and (bottom - top) <= MAX_PAGE_DIMENSION
    )


def _intersection(
    first: tuple[float, float, float, float],
    second: tuple[float, float, float, float],
) -> tuple[float, float, float, float] | None:
    result = (max(first[0], second[0]), max(first[1], second[1]), min(first[2], second[2]), min(first[3], second[3]))
    return result if result[2] > result[0] and result[3] > result[1] else None


def _safe_object_bbox(obj: dict[str, Any], page_bbox: tuple[float, float, float, float]) -> bool:
    bbox = _read_bbox((obj.get("x0"), obj.get("top"), obj.get("x1"), obj.get("bottom")))
    if bbox is None:
        return False
    x0, top, x1, bottom = bbox
    px0, ptop, px1, pbottom = page_bbox
    return (
        x1 >= x0
        and bottom >= top
        and x0 >= px0 - 1
        and top >= ptop - 1
        and x1 <= px1 + 1
        and bottom <= pbottom + 1
        and max(abs(x0), abs(top), abs(x1), abs(bottom)) <= MAX_PAGE_DIMENSION * 2
    )


def _inside_or_touching(
    bbox: tuple[float, float, float, float], page_bbox: tuple[float, float, float, float]
) -> bool:
    return _intersection(bbox, page_bbox) is not None


def _center_inside(
    bbox: tuple[float, float, float, float], container: tuple[float, float, float, float]
) -> bool:
    cx = (bbox[0] + bbox[2]) / 2
    cy = (bbox[1] + bbox[3]) / 2
    return container[0] <= cx <= container[2] and container[1] <= cy <= container[3]


def _safe_drawing_geometry(
    lines: list[dict[str, Any]],
    rects: list[dict[str, Any]],
    curves: list[dict[str, Any]],
    bbox: tuple[float, float, float, float],
) -> bool:
    for obj in (*lines, *rects, *curves):
        if not _safe_object_bbox(obj, bbox):
            return False
        if obj.get("object_type") == "curve":
            points = obj.get("pts", ())
            if not isinstance(points, (list, tuple)) or len(points) > MAX_CURVE_POINTS:
                return False
            if any(
                not isinstance(point, (tuple, list))
                or len(point) != 2
                or not all(isinstance(value, (int, float)) and math.isfinite(value) for value in point)
                or point[0] < bbox[0] - 1
                or point[0] > bbox[2] + 1
                or point[1] < bbox[1] - 1
                or point[1] > bbox[3] + 1
                for point in points
            ):
                return False
    return True


def _merged_axis_counts(edges: list[dict[str, Any]]) -> tuple[int, int]:
    """Mirror pdfplumber 0.11.9's lines-strategy edge preflight.

    The raw edge count is capped before this call. Reusing the pinned
    ``merge_edges`` implementation keeps the gate aligned with TableFinder's
    snap/join geometry without letting a dense raw grid reach intersections.
    """
    candidates = [
        edge
        for edge in edges
        if (edge.get("orientation") == "v" and edge.get("height", 0) >= 1)
        or (edge.get("orientation") == "h" and edge.get("width", 0) >= 1)
    ]
    merged = merge_edges(
        candidates,
        snap_x_tolerance=_TABLE_SETTINGS["snap_tolerance"],
        snap_y_tolerance=_TABLE_SETTINGS["snap_tolerance"],
        join_x_tolerance=_TABLE_SETTINGS["join_tolerance"],
        join_y_tolerance=_TABLE_SETTINGS["join_tolerance"],
    )
    merged = [
        edge
        for edge in merged
        if (edge.get("orientation") == "v" and edge.get("height", 0) >= _TABLE_SETTINGS["edge_min_length"])
        or (edge.get("orientation") == "h" and edge.get("width", 0) >= _TABLE_SETTINGS["edge_min_length"])
    ]
    return (
        sum(edge.get("orientation") == "v" for edge in merged),
        sum(edge.get("orientation") == "h" for edge in merged),
    )


def _project_tables(
    page: Any, visible_bbox: BBox, issues: set[str]
) -> tuple[list[tuple[BBox, TableRows]], set[int]]:
    found_tables = page.find_tables(table_settings=_TABLE_SETTINGS)
    if len(found_tables) > MAX_TABLES:
        issues.add("table_limit")
        return [], set()

    candidates: list[tuple[BBox, Any]] = []
    for table in found_tables:
        bbox = _read_bbox(table.bbox)
        if bbox is None or not _safe_object_bbox(
            {"x0": bbox[0], "top": bbox[1], "x1": bbox[2], "bottom": bbox[3]}, visible_bbox
        ):
            issues.add("table_limit")
            continue
        candidates.append((bbox, table))
    if not candidates:
        return [], set()

    ambiguous = _overlapping_table_boxes([bbox for bbox, _ in candidates])
    if ambiguous:
        issues.add("table_limit")

    chars = page.chars
    # Store each glyph's position in the deduplicated page. Sorting by vertical
    # center bounds cell scans to their own vertical extent.
    centers = sorted(
        ((char["top"] + char["bottom"]) / 2, index, (char["x0"] + char["x1"]) / 2)
        for index, char in enumerate(chars)
    )
    tables = []
    owners: dict[int, int] = {}
    conflicts: set[int] = set()
    for bbox, table in candidates:
        if bbox in ambiguous:
            continue
        table_rows = table.rows
        result = _extract_table(table_rows, bbox, chars, centers, issues)
        if result is None:
            issues.add("table_limit")
            continue
        rows, claimed = result
        rows.column_spans = _ruled_column_spans(table_rows)
        table_index = len(tables)
        tables.append((bbox, rows, _strip_spans(table_rows)))
        for glyph in claimed:
            owner = owners.setdefault(glyph, table_index)
            if owner != table_index:
                conflicts.update((owner, table_index))
    if conflicts:
        issues.add("table_limit")
    return (
        _join_ruled_strips([table for index, table in enumerate(tables) if index not in conflicts]),
        {glyph for glyph, owner in owners.items() if owner not in conflicts},
    )


def _strip_spans(table_rows):
    if any(len(row.cells) != 1 or row.cells[0] is None for row in table_rows):
        return ()
    return tuple((row.cells[0][1], row.cells[0][3]) for row in table_rows)


def _ruled_column_spans(table_rows):
    widest = max(len(row.cells) for row in table_rows)
    for row in table_rows:
        if len(row.cells) == widest and all(cell is not None for cell in row.cells):
            spans = tuple((cell[0], cell[2]) for cell in row.cells)
            if all(left[1] <= right[0] for left, right in zip(spans, spans[1:])):
                return spans
    return ()


def _join_ruled_strips(tables):
    """Join adjoining one-column strips only when their individual rows match."""
    ordered = sorted(tables, key=lambda item: item[0][0])
    consumed = set()
    result = []
    for index, (bbox, rows, spans) in enumerate(ordered):
        if index in consumed:
            continue
        group = [index]
        right = bbox[2]
        if spans and any(row[0] and not _ALIGNED_NUMBER.fullmatch(row[0]) for row in rows):
            for other_index in range(index + 1, len(ordered)):
                other_bbox, other_rows, other_spans = ordered[other_index]
                if (other_index not in consumed and 0 <= other_bbox[0] - right <= 24
                        and _matching_strips(rows, spans, other_rows, other_spans)):
                    group.append(other_index)
                    right = other_bbox[2]
        if 3 <= len(group) <= 8 and len(rows) * len(group) <= MAX_TABLE_CELLS:
            merged = AlignedRows([[ordered[column][1][row][0] for column in group] for row in range(len(rows))])
            if all(len(json.dumps(row, ensure_ascii=False, separators=(',', ':')).encode('utf-8'))
                   <= MAX_TABLE_ROW_UTF8_BYTES for row in merged):
                merged.column_spans = tuple((ordered[column][0][0], ordered[column][0][2]) for column in group)
                result.append(((bbox[0], bbox[1], right, bbox[3]), merged))
                consumed.update(group[1:])
                continue
        result.append((bbox, rows))
    return result


def _matching_strips(label_rows, label_spans, value_rows, value_spans):
    if len(label_spans) != len(value_spans):
        return False
    if any(max(abs(top - other_top), abs(bottom - other_bottom)) > 2
           for (top, bottom), (other_top, other_bottom) in zip(label_spans, value_spans)):
        return False
    if any(bool(label[0]) != bool(value[0]) for label, value in zip(label_rows, value_rows)):
        return False
    return sum(bool(value[0] and _ALIGNED_NUMBER.fullmatch(value[0])) for value in value_rows) >= 2


def _table_shape_within_limits(table_rows: Any) -> bool:
    if not isinstance(table_rows, (list, tuple)) or not table_rows or len(table_rows) > MAX_TABLE_ROWS:
        return False
    cell_count = 0
    for row in table_rows:
        cells = getattr(row, "cells", None)
        if not isinstance(cells, (list, tuple)) or not cells or len(cells) > MAX_TABLE_COLUMNS:
            return False
        cell_count += len(cells)
        if cell_count > MAX_TABLE_CELLS:
            return False
    return True


def _extract_table(
    table_rows: Any,
    bbox: BBox,
    chars: list[dict[str, Any]],
    centers: list[tuple[float, int, float]],
    issues: set[str],
) -> tuple[TableRows, set[int]] | None:
    if not _table_shape_within_limits(table_rows):
        return None
    rows: TableRows = []
    claimed: set[int] = set()
    for table_row in table_rows:
        row: list[str | None] = []
        for cell in table_row.cells:
            if cell is None:
                row.append(None)
                continue
            cell_bbox = _read_bbox(cell)
            if cell_bbox is None or not _safe_bbox(cell_bbox) or _intersection(cell_bbox, bbox) != cell_bbox:
                return None
            left, top, right, bottom = cell_bbox
            # Use the same half-open center rule and text extraction defaults
            # as the pinned pdfplumber Table.extract, preserving source order.
            start = bisect_left(centers, (top, -1, 0.0))
            stop = bisect_left(centers, (bottom, -1, 0.0))
            indices = sorted(index for _, index, x in centers[start:stop] if left <= x < right)
            text = _clean_text(extract_text([chars[index] for index in indices]), issues, preserve_newlines=True)
            if text:
                if not claimed.isdisjoint(indices):
                    return None
                claimed.update(indices)
            row.append(text)
        encoded = json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(encoded) > MAX_TABLE_ROW_UTF8_BYTES:
            return None
        rows.append(row)
    return ProjectedRows(rows), claimed


def _overlapping_table_boxes(
    boxes: list[tuple[float, float, float, float]]
) -> set[tuple[float, float, float, float]]:
    ambiguous: set[tuple[float, float, float, float]] = set()
    for index, first in enumerate(boxes):
        for second in boxes[index + 1 :]:
            overlap = _intersection(first, second)
            if overlap is None:
                continue
            area = (overlap[2] - overlap[0]) * (overlap[3] - overlap[1])
            first_area = (first[2] - first[0]) * (first[3] - first[1])
            second_area = (second[2] - second[0]) * (second[3] - second[1])
            if area / min(first_area, second_area) >= 0.1:
                ambiguous.update((first, second))
    return ambiguous


def _clean_text(value: Any, issues: set[str], preserve_newlines: bool = False) -> str:
    if not isinstance(value, str):
        return ""
    text = unicodedata.normalize("NFC", value)
    if "\ufffd" in text or re.search(r"\(cid:\d+\)", text, flags=re.IGNORECASE):
        issues.add("text_encoding")
    safe_chars: list[str] = []
    for char in text:
        category = unicodedata.category(char)
        if char in {"\r", "\n"} and preserve_newlines:
            safe_chars.append("\n")
            continue
        if category in {"Cc", "Cs"}:
            safe_chars.append(" ")
            issues.add("text_encoding")
        elif category == "Cf" and char not in {"\u200c", "\u200d"}:
            issues.add("text_encoding")
        else:
            safe_chars.append(char)
    if preserve_newlines:
        return "\n".join(" ".join(line.split()) for line in "".join(safe_chars).splitlines()).strip("\n")
    return " ".join("".join(safe_chars).split())


def _group_words_into_lines(words: list[dict[str, Any]]) -> list[dict[str, Any]]:
    lines: list[dict[str, Any]] = []
    for word in sorted(words, key=lambda item: (item["bbox"][1], item["bbox"][0], item["text"])):
        bbox = word["bbox"]
        top, bottom = bbox[1], bbox[3]
        height = max(1.0, bottom - top)
        candidates = []
        for line in lines:
            tolerance = max(2.0, min(4.0, min(height, line["height"]) * 0.3))
            vertical_overlap = min(bottom, line["bottom"]) - max(top, line["top"])
            if abs(top - line["top"]) <= tolerance or vertical_overlap >= 0.45 * min(height, line["height"]):
                candidates.append((abs(top - line["top"]), line))
        if candidates:
            line = min(candidates, key=lambda item: item[0])[1]
            line["words"].append(word)
            line["top"] = min(line["top"], top)
            line["bottom"] = max(line["bottom"], bottom)
            line["x0"] = min(line["x0"], bbox[0])
            line["x1"] = max(line["x1"], bbox[2])
            line["height"] = line["bottom"] - line["top"]
        else:
            lines.append({"top": top, "bottom": bottom, "x0": bbox[0], "x1": bbox[2], "height": height, "words": [word]})
    for line in lines:
        line["words"].sort(key=lambda item: (item["bbox"][0], item["bbox"][1]))
    return sorted(lines, key=lambda line: (line["top"], line["x0"]))


def _line_text(words: Iterable[dict[str, Any]]) -> str:
    parts: list[str] = []
    for word in words:
        text = word["text"]
        if not text:
            continue
        if parts and not (_is_cjk(parts[-1][-1]) and _is_cjk(text[0])):
            parts.append(" ")
        parts.append(text)
    return "".join(parts).strip()


def _is_cjk(char: str) -> bool:
    return unicodedata.east_asian_width(char) in {"W", "F"}


def _word_center_x(word: dict[str, Any]) -> float:
    return (word["bbox"][0] + word["bbox"][2]) / 2


def _safe_column_split(lines: list[dict[str, Any]], page_width: float) -> float | None:
    min_gap = max(24.0, page_width * 0.04)
    gap_midpoints: list[float] = []
    for line in lines:
        words = line["words"]
        for left, right in zip(words, words[1:]):
            gap = right["bbox"][0] - left["bbox"][2]
            if gap >= min_gap:
                gap_midpoints.append((left["bbox"][2] + right["bbox"][0]) / 2)
    if len(gap_midpoints) < 2:
        return None

    clusters: list[list[float]] = []
    for value in sorted(gap_midpoints):
        if not clusters or value - median(clusters[-1]) > 16:
            clusters.append([value])
        else:
            clusters[-1].append(value)
    candidates = []
    for cluster in clusters:
        if len(cluster) < 2:
            continue
        split = median(cluster)
        left_words = [word for line in lines for word in line["words"] if _word_center_x(word) < split]
        right_words = [word for line in lines for word in line["words"] if _word_center_x(word) >= split]
        if len(left_words) < 4 or len(right_words) < 4:
            continue
        # A spanning title, footer, or other uncertain line disables this guess.
        if any(word["bbox"][0] < split < word["bbox"][2] for line in lines for word in line["words"]):
            continue
        dual_lines = 0
        for line in lines:
            has_left = any(_word_center_x(word) < split for word in line["words"])
            has_right = any(_word_center_x(word) >= split for word in line["words"])
            if has_left and has_right:
                dual_lines += 1
        if dual_lines >= 2:
            candidates.append((len(cluster), split))
    return max(candidates)[1] if candidates else None


def _residual_drawing_count(
    lines: list[dict[str, Any]],
    rects: list[dict[str, Any]],
    curves: list[dict[str, Any]],
    table_boxes: list[tuple[float, float, float, float]],
) -> int:
    return sum(
        1
        for obj in (*lines, *rects, *curves)
        if not any(
            _center_inside(
                (obj.get("x0", 0), obj.get("top", 0), obj.get("x1", 0), obj.get("bottom", 0)),
                table_bbox,
            )
            for table_bbox in table_boxes
        )
    )


def _has_recognizable_vector_graphic(
    lines: list[dict[str, Any]],
    rects: list[dict[str, Any]],
    curves: list[dict[str, Any]],
    table_boxes: list[tuple[float, float, float, float]],
    residual_count: int,
    has_text: bool,
) -> bool:
    if residual_count == 0:
        return False
    if not has_text:
        return True
    residual_curves = [
        obj for obj in curves
        if not any(_center_inside(_object_bbox(obj), table_bbox) for table_bbox in table_boxes)
    ]
    for bbox in map(_object_bbox, residual_curves):
        x0, top, x1, bottom = bbox
        if (x1 - x0) >= 30 and (bottom - top) >= 30:
            return True
    residual_rects = [
        obj for obj in rects
        if not any(_center_inside(_object_bbox(obj), table_bbox) for table_bbox in table_boxes)
    ]
    residual_lines = [
        obj for obj in lines
        if not any(_center_inside(_object_bbox(obj), table_bbox) for table_bbox in table_boxes)
    ]
    vertical = horizontal = diagonal = 0
    for line in residual_lines:
        bbox = _object_bbox(line)
        width = abs(bbox[2] - bbox[0])
        height = abs(bbox[3] - bbox[1])
        if width <= 0.5 and height > 0.5:
            vertical += 1
        elif height <= 0.5 and width > 0.5:
            horizontal += 1
        else:
            diagonal += 1
    if len(residual_rects) >= 2 or (
        residual_count >= 8
        and (residual_curves or residual_rects or (vertical >= 2 and horizontal >= 2) or diagonal >= 4)
    ):
        return True
    return False


def _object_bbox(obj: dict[str, Any]) -> tuple[float, float, float, float]:
    return (float(obj.get("x0", 0)), float(obj.get("top", 0)), float(obj.get("x1", 0)), float(obj.get("bottom", 0)))
