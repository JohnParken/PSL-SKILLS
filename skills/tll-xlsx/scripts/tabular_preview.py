# SPDX-License-Identifier: MIT
"""Return a bounded, physical-cell preview through the XLSX stream provider."""

from contextlib import closing
from datetime import date, datetime
from decimal import Decimal
import re


MAX_CELLS = 256
MAX_COLUMNS = 256
MAX_EXCEL_ROWS = 1048576
MAX_EXCEL_COLUMNS = 16384
MAX_MERGE_RANGES = 256
CELL_SELECTION = re.compile(
    r"([A-Za-z]{1,3})([1-9][0-9]{0,6})(?::([A-Za-z]{1,3})([1-9][0-9]{0,6}))?",
    re.ASCII,
)


def _column_number(letters):
    """Convert ASCII spreadsheet column letters to a 1-based index."""
    column = 0
    for letter in letters.upper():
        column = column * 26 + ord(letter) - ord("A") + 1
    if column > MAX_EXCEL_COLUMNS:
        raise ValueError("Selection is outside worksheet column bounds")
    return column


def _column_letters(column):
    """Convert a 1-based column index to its spreadsheet letters."""
    letters = ""
    while column:
        column, remainder = divmod(column - 1, 26)
        letters = chr(65 + remainder) + letters
    return letters


def _coordinate(row, column):
    """Format a physical worksheet coordinate."""
    return f"{_column_letters(column)}{row}"


def _parse_selection(selection):
    """Return normalized selection text and physical bounds."""
    if not isinstance(selection, str):
        raise ValueError("Selection must be A1 or A1:B2")
    match = CELL_SELECTION.fullmatch(selection)
    if match is None:
        raise ValueError("Selection must be A1 or A1:B2")
    first_column = _column_number(match.group(1))
    first_row = int(match.group(2))
    last_column = _column_number(match.group(3) or match.group(1))
    last_row = int(match.group(4) or match.group(2))
    if max(first_row, last_row) > MAX_EXCEL_ROWS:
        raise ValueError("Selection is outside worksheet row bounds")
    if first_row > last_row or first_column > last_column:
        raise ValueError("Selection coordinates must be in ascending order")
    width = last_column - first_column + 1
    height = last_row - first_row + 1
    if width > MAX_COLUMNS:
        raise ValueError("Selection exceeds 256 columns")
    if width * height > MAX_CELLS:
        raise ValueError("Selection exceeds 256 cells; reduce the selection")
    first = _coordinate(first_row, first_column)
    is_single = match.group(3) is None
    if is_single:
        normalized = first
    else:
        normalized = f"{first}:{_coordinate(last_row, last_column)}"
    return normalized, (first_row, first_column, last_row, last_column)


def _cell_value(value):
    """Convert streamed scalar values to JSON-safe, precision-preserving values."""
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    raise ValueError("Unsupported streamed cell value type")


def _merge_ranges(raw_merges, bounds):
    """Format intersecting merge metadata with a strict output bound."""
    if not isinstance(raw_merges, (list, tuple)):
        raise ValueError("Invalid merged-range metadata")
    top, left, bottom, right = bounds
    output = []
    spilled = False
    truncated = len(raw_merges) > MAX_MERGE_RANGES
    for item in raw_merges[:MAX_MERGE_RANGES]:
        if not isinstance(item, (list, tuple)) or len(item) != 4:
            raise ValueError("Invalid merged-range coordinates")
        start, first, end, last = item
        if any(isinstance(value, bool) or not isinstance(value, int) for value in item):
            raise ValueError("Invalid merged-range coordinates")
        if not (1 <= start <= end <= MAX_EXCEL_ROWS and
                1 <= first <= last <= MAX_EXCEL_COLUMNS):
            raise ValueError("Merged range is outside worksheet bounds")
        if end < top or start > bottom or last < left or first > right:
            raise ValueError("Merged range does not intersect selection")
        spilled |= start < top or end > bottom or first < left or last > right
        output.append(
            f"{_coordinate(start, first)}:{_coordinate(end, last)}"
        )
    return output, spilled, truncated


def preview(name, sheet, selection, stream_source):
    """Read at most 256 selected physical cells and preserve source uncertainty."""
    if not isinstance(name, str) or not name.strip():
        raise ValueError("Expected a non-empty file name")
    if not isinstance(sheet, str) or not sheet.strip():
        raise ValueError("Expected a non-empty worksheet name")
    if not callable(stream_source):
        raise ValueError("Expected the tabular stream provider")
    selected_range, bounds = _parse_selection(selection)
    top, left, bottom, right = bounds
    spec = {
        "file": name,
        "sheet": sheet,
        "range": selected_range,
        "header_rows": top,
        "fill_merged": True,
    }
    streamed_cells = {}
    streamed_rows = set()
    formula_caches_used = 0
    with stream_source(spec, bounds) as (iterator, evidence):
        with closing(iterator):
            if not isinstance(evidence, dict):
                raise ValueError("Stream provider returned invalid evidence")
            for row_number, row_cells in iterator:
                if (isinstance(row_number, bool) or not isinstance(row_number, int)
                        or not top <= row_number <= bottom):
                    raise ValueError("Stream provider returned a row outside selection")
                if row_number in streamed_rows or not isinstance(row_cells, dict):
                    raise ValueError("Stream provider returned invalid worksheet rows")
                streamed_rows.add(row_number)
                for column, cell in row_cells.items():
                    if (isinstance(column, bool) or not isinstance(column, int)
                            or not left <= column <= right):
                        raise ValueError("Stream provider returned a cell outside selection")
                    if not isinstance(cell, (list, tuple)) or len(cell) != 3:
                        raise ValueError("Stream provider returned an invalid cell")
                    value, reason, formula = cell
                    if reason is not None and not isinstance(reason, str):
                        raise ValueError("Stream provider returned an invalid cell reason")
                    if not isinstance(formula, bool):
                        raise ValueError("Stream provider returned an invalid formula flag")
                    if formula and reason is None:
                        formula_caches_used += 1
                    streamed_cells[(row_number, column)] = (
                        _cell_value(value), reason, formula
                    )
    return _result(
        name, sheet, selected_range, bounds, evidence,
        streamed_cells, formula_caches_used,
    )


def _result(name, sheet, selected_range, bounds, evidence, streamed_cells,
            formula_caches_used):
    """Build the public preview after the source iterator reached EOF."""
    top, left, bottom, right = bounds
    partial = False
    cells = []
    for row_number in range(top, bottom + 1):
        for column in range(left, right + 1):
            value, reason, formula = streamed_cells.get(
                (row_number, column), (None, None, False)
            )
            partial |= reason is not None
            cells.append({
                "coordinate": _coordinate(row_number, column),
                "value": value,
                "formula": formula,
                "reason": reason,
            })
    source_status = evidence.get("source_status", "selected_sheet_only")
    if not isinstance(source_status, str) or not source_status:
        raise ValueError("Stream provider returned an invalid source status")
    partial |= bool(
        source_status == "partial"
        or evidence.get("status") == "partial"
        or evidence.get("partial") is True
        or evidence.get("range_status") == "partial"
        or evidence.get("missing_shared_strings")
        or evidence.get("unreadable_shared_strings")
    )
    merged_ranges, spilled_merges, truncated_merges = _merge_ranges(
        evidence.get("_merges", []), bounds
    )
    partial |= spilled_merges or truncated_merges
    digest = evidence.get("sha256")
    if not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest):
        raise ValueError("Stream provider returned an invalid source SHA-256")
    result = {
        "schema_version": "tabular_preview_v1",
        "status": "partial" if partial else "ok",
        "partial": partial,
        "file": name,
        "sheet": evidence.get("sheet", sheet),
        "range": selected_range,
        "sha256": digest,
        "source_status": source_status,
        "input_mode": evidence.get("input_mode", "ooxml_stream"),
        "coverage": "selected_range_only",
        "cells": cells,
        "merged_ranges": merged_ranges,
        "merge_ranges_truncated": truncated_merges,
        "formula_caches_used": formula_caches_used,
        "review_required": True,
        "safe_for_automatic_handoff": False,
    }
    if evidence.get('xml_isolation'):
        result['xml_isolation'] = evidence['xml_isolation']
    if not isinstance(result["sheet"], str) or not result["sheet"].strip():
        raise ValueError("Stream provider returned an invalid worksheet name")
    return result
