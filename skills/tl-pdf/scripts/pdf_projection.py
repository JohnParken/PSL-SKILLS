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
    page: Any, *, separate_footer: bool = False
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
        issues.add("page_limit")
        return [], sorted(issues), None
    for image in images:
        if not _safe_object_bbox(image, visible_bbox):
            issues.add("page_limit")
            return [], sorted(issues), None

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
    table_boxes = [bbox for bbox, _ in accepted_tables]
    footer = None
    if separate_footer and table_boxes and text_lines:
        footer = _centered_numeric_footer(text_lines, table_boxes, visible_bbox)
        if footer is not None:
            text_lines.pop()
    has_tables = bool(accepted_tables)
    column_split = None if has_tables else _safe_column_split(text_lines, width)
    text_items: list[tuple[float, float, Any]] = []
    column_blocks: list[str] = []
    if column_split is None:
        for line in text_lines:
            text = _line_text(line["words"])
            if text:
                text_items.append((line["top"], line["x0"], text))
    else:
        left_lines: list[tuple[float, float, Any]] = []
        right_lines: list[tuple[float, float, Any]] = []
        for line in text_lines:
            left = [word for word in line["words"] if _word_center_x(word) < column_split]
            right = [word for word in line["words"] if _word_center_x(word) >= column_split]
            if left:
                value = _line_text(left)
                if value:
                    left_lines.append((line["top"], line["x0"], value))
            if right:
                value = _line_text(right)
                if value:
                    right_lines.append((line["top"], line["x0"], value))
        if left_lines:
            column_blocks.append("\n".join(item[2] for item in sorted(left_lines)))
        if right_lines:
            column_blocks.append("\n".join(item[2] for item in sorted(right_lines)))

    residual_drawings = _residual_drawing_count(lines, rects, curves, table_boxes)
    has_text = bool(normalized_words)
    has_vector_graphic = _has_recognizable_vector_graphic(
        lines, rects, curves, table_boxes, residual_drawings, has_text
    )
    if has_vector_graphic:
        issues.add("graphics_unread")

    if column_split is not None:
        blocks: list[Any] = list(column_blocks)
    else:
        items = list(text_items)
        items.extend((bbox[1], bbox[0], rows) for bbox, rows in accepted_tables)
        items.sort(key=lambda item: (item[0], item[1], 0 if isinstance(item[2], list) else 1))
        blocks = []
        prose_lines: list[str] = []
        for _, _, item in items:
            if isinstance(item, list):
                if prose_lines:
                    blocks.append("\n".join(prose_lines))
                    prose_lines.clear()
                blocks.append(item)
            else:
                prose_lines.append(item)
        if prose_lines:
            blocks.append("\n".join(prose_lines))
    if len(json.dumps(blocks, ensure_ascii=False, separators=(",", ":"))) > MAX_OUTPUT_CHARACTERS:
        issues.add("page_limit")
        return [], sorted(issues), None
    return blocks, sorted(issues), footer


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
    tables: list[tuple[BBox, TableRows]] = []
    owners: dict[int, int] = {}
    conflicts: set[int] = set()
    for bbox, table in candidates:
        if bbox in ambiguous:
            continue
        result = _extract_table(table.rows, bbox, chars, centers, issues)
        if result is None:
            issues.add("table_limit")
            continue
        rows, claimed = result
        table_index = len(tables)
        tables.append((bbox, rows))
        for glyph in claimed:
            owner = owners.setdefault(glyph, table_index)
            if owner != table_index:
                conflicts.update((owner, table_index))
    if conflicts:
        issues.add("table_limit")
    return (
        [table for index, table in enumerate(tables) if index not in conflicts],
        {glyph for glyph, owner in owners.items() if owner not in conflicts},
    )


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
    return rows, claimed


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
    if any(
        (obj["x1"] - obj["x0"]) >= 30 and (obj["bottom"] - obj["top"]) >= 30
        for obj in map(_object_bbox, residual_curves)
    ):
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
