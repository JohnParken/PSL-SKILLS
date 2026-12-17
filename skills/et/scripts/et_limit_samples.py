# SPDX-License-Identifier: MIT
"""Build bounded BIFF8 head and tail previews from a discovery report."""

import re

from tabular_preview import preview
from tabular_stream import _letter

MAX_BIFF8_ROWS = 65536
MAX_BIFF8_COLUMNS = 256
SAMPLE_ROW_COUNT = 3
SAMPLE_COLUMN_COUNT = 4
CELL_RANGE = re.compile(
    r"([A-Za-z]{1,3})([1-9][0-9]{0,6})(?::([A-Za-z]{1,3})([1-9][0-9]{0,6}))?",
    re.ASCII,
)
HEADER_ROWS = re.compile(r"([1-9][0-9]{0,4})(?::([1-9][0-9]{0,4}))?", re.ASCII)


def _column_number(letters):
    """Convert ASCII worksheet column letters to a 1-based index."""
    number = 0
    for letter in letters.upper():
        number = number * 26 + ord(letter) - ord("A") + 1
    return number


def _is_integer(value):
    """Accept integer row counts while excluding booleans."""
    return isinstance(value, int) and not isinstance(value, bool)


def _range_bounds(value):
    """Parse an A1 rectangle without applying the preview cell-count limit."""
    if not isinstance(value, str):
        return None
    match = CELL_RANGE.fullmatch(value)
    if match is None:
        return None
    top = int(match.group(2))
    left = _column_number(match.group(1))
    bottom = int(match.group(4) or match.group(2))
    right = _column_number(match.group(3) or match.group(1))
    if (top > bottom or left > right or bottom > MAX_BIFF8_ROWS
            or right > MAX_BIFF8_COLUMNS):
        return None
    return top, left, bottom, right


def _header_bounds(value):
    """Parse the physical header rows recorded by tabular discovery."""
    if _is_integer(value):
        first = last = value
    elif isinstance(value, str):
        match = HEADER_ROWS.fullmatch(value)
        if match is None:
            return None
        first = int(match.group(1))
        last = int(match.group(2) or match.group(1))
    else:
        return None
    if last < first or last > MAX_BIFF8_ROWS:
        return None
    return first, last


def _selection(top, left, bottom, right):
    """Format a validated physical rectangle for the preview provider."""
    return f"{_letter(left)}{top}:{_letter(right)}{bottom}"


def _preview_page(filename, sheet, selection_text, selected):
    """Return one page, or None when the bounded provider cannot supply it."""
    if selection_text is None:
        return None
    try:
        return preview(filename, sheet, selection_text, selected)
    except (ValueError, OSError, OverflowError):
        return None


def _bounded_page(filename, sheet, selected, top, left, bottom, right):
    """Preview a two- or three-row physical rectangle."""
    if bottom - top + 1 < 2:
        return None
    selection_text = _selection(top, left, bottom, right)
    return _preview_page(filename, sheet, selection_text, selected)


def _candidate_pages(filename, sheet, candidate, observed_last_row, selected):
    """Sample valid coordinates from the first discovered candidate."""
    if not isinstance(candidate, dict):
        return None
    bounds = _range_bounds(candidate.get("range"))
    if bounds is None:
        return None
    candidate_top, left, candidate_bottom, right = bounds
    sample_right = min(right, left + SAMPLE_COLUMN_COUNT - 1)
    pages = {}
    header = _header_bounds(candidate.get("header_rows"))
    if (header is not None and header[0] == candidate_top
            and header[1] <= candidate_bottom):
        head_bottom = min(candidate_top + SAMPLE_ROW_COUNT - 1, candidate_bottom)
        head = _bounded_page(
            filename, sheet, selected, candidate_top, left, head_bottom, sample_right
        )
        if head is not None:
            pages["head"] = head
    if observed_last_row is not None and candidate_top <= observed_last_row:
        tail_top = max(candidate_top, observed_last_row - SAMPLE_ROW_COUNT + 1)
        tail = _bounded_page(
            filename, sheet, selected, tail_top, left, observed_last_row, sample_right
        )
        if tail is not None:
            pages["tail"] = tail
    return pages


def _extent_pages(filename, sheet, report, observed_last_row, selected):
    """Sample the reported probe rectangle when discovery found no candidate."""
    bounds = _range_bounds(report.get("sample_range"))
    observed_last_column = report.get("observed_last_column")
    if (bounds is None or not _is_integer(observed_last_column)
            or not 1 <= observed_last_column <= MAX_BIFF8_COLUMNS
            or observed_last_row is None):
        return {}
    sample_top, sample_left, sample_bottom, sample_right = bounds
    sample_right = min(
        sample_right,
        observed_last_column,
        sample_left + SAMPLE_COLUMN_COUNT - 1,
    )
    if sample_right < sample_left:
        return {}
    pages = {}
    head_bottom = min(sample_top + SAMPLE_ROW_COUNT - 1, sample_bottom, observed_last_row)
    head = _bounded_page(
        filename, sheet, selected, sample_top, sample_left, head_bottom, sample_right
    )
    if head is not None:
        pages["head"] = head
    tail_top = max(sample_top, observed_last_row - SAMPLE_ROW_COUNT + 1)
    tail = _bounded_page(
        filename, sheet, selected, tail_top, sample_left, observed_last_row, sample_right
    )
    if tail is not None:
        pages["tail"] = tail
    return pages


def sample_pages(filename, report, selected):
    """Return bounded previews anchored to the candidate or safe sheet extent."""
    pages = {}
    if not isinstance(report, dict) or not callable(selected):
        return pages
    sheet = report.get("sheet")
    if not isinstance(sheet, str) or not sheet.strip():
        return pages
    observed_last_row = report.get("observed_last_row")
    if (not _is_integer(observed_last_row)
            or not 1 <= observed_last_row <= MAX_BIFF8_ROWS):
        observed_last_row = None
    candidates = report.get("candidates")
    candidate = candidates[0] if isinstance(candidates, (list, tuple)) and candidates else None
    candidate_pages = _candidate_pages(
        filename, sheet, candidate, observed_last_row, selected
    )
    if candidate_pages is not None:
        return candidate_pages
    return _extent_pages(filename, sheet, report, observed_last_row, selected)
