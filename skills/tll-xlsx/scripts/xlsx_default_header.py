#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Infer bounded geometry for short grouped spreadsheet headers.

The caller must validate cell literals and sheet limits before calling this
module. This function considers only the supplied consecutive header rows; it
does not classify body rows or decide whether a label describes a column.
"""
from bisect import bisect_left
from collections.abc import Mapping, Set


_MAX_COLUMNS = 16_384
_MAX_DEPTH = 4
_MAX_GEOMETRY_CELLS = _MAX_COLUMNS * _MAX_DEPTH


def _valid_label(value):
    return (
        type(value) is str
        and bool(value.strip())
        and len(value) <= 64
        and len(value.splitlines()) <= 3
    )


def _candidate_anchors(rows, first_row, depth):
    anchors = {}
    for row_number in range(first_row, first_row + depth):
        row = rows.get(row_number, {})
        if not isinstance(row, Mapping):
            return None
        row_anchors = []
        for column, value in row.items():
            if type(column) is not int or not 1 <= column <= _MAX_COLUMNS:
                return None
            # A present None denotes an occupied non-text, formula, or empty
            # string cell. It is not equivalent to a missing cell.
            if not _valid_label(value):
                return None
            row_anchors.append(column)
        if not row_anchors:
            return None
        anchors[row_number] = sorted(row_anchors)
    if len(anchors[first_row]) < 2:
        return None
    return anchors


def _has_label_below(anchors, row_number, left, right, final_row):
    for lower_row in range(row_number + 1, final_row + 1):
        lower_anchors = anchors[lower_row]
        index = bisect_left(lower_anchors, left)
        if index < len(lower_anchors) and lower_anchors[index] <= right:
            return True
    return False


def _protection_index(protected, first_row, final_row, first_col, last_col):
    by_row = {}
    for coordinate in protected:
        if not isinstance(coordinate, tuple) or len(coordinate) != 2:
            continue
        row, column = coordinate
        if (
            type(row) is int
            and type(column) is int
            and first_row <= row <= final_row
            and first_col <= column <= last_col
        ):
            by_row.setdefault(row, []).append(column)
    for columns in by_row.values():
        columns.sort()
    return by_row


def _merge_is_protected(merge, protected_by_row):
    top, left, bottom, right = merge
    for row in range(top, bottom + 1):
        columns = protected_by_row.get(row, ())
        index = bisect_left(columns, left)
        if index < len(columns) and columns[index] <= right:
            return True
    return False


def _build_candidate(anchors, first_row, depth, protected):
    final_row = first_row + depth - 1
    top_anchors = anchors[first_row]
    first_col = top_anchors[0]
    last_col = max(column for row_anchors in anchors.values() for column in row_anchors)
    width = last_col - first_col + 1
    if width > _MAX_COLUMNS or width * depth > _MAX_GEOMETRY_CELLS:
        return None
    if any(column < first_col for row in range(first_row + 1, final_row + 1)
           for column in anchors[row]):
        return None

    protected_by_row = _protection_index(
        protected, first_row, final_row, first_col, last_col
    )
    merges = []
    has_horizontal_parent = False

    def add_merge(merge):
        if _merge_is_protected(merge, protected_by_row):
            return False
        merges.append(merge)
        return True

    def build_node(row_number, left, right):
        nonlocal has_horizontal_parent
        if not _has_label_below(anchors, row_number, left, right, final_row):
            if right != left:
                return False
            if row_number < final_row and not add_merge(
                (row_number, left, final_row, right)
            ):
                return False
            return True

        child_row = row_number + 1
        child_anchors = anchors[child_row]
        first_child = bisect_left(child_anchors, left)
        last_child = bisect_left(child_anchors, right + 1)
        children = child_anchors[first_child:last_child]
        if len(children) < 2 or children[0] != left:
            return False

        if right > left:
            has_horizontal_parent = True
            if not add_merge((row_number, left, row_number, right)):
                return False

        for index, child_left in enumerate(children):
            child_right = children[index + 1] - 1 if index + 1 < len(children) else right
            if not build_node(child_row, child_left, child_right):
                return False
        return True

    for index, left in enumerate(top_anchors):
        right = top_anchors[index + 1] - 1 if index + 1 < len(top_anchors) else last_col
        if not build_node(first_row, left, right):
            return None

    if not has_horizontal_parent:
        return None
    return (
        final_row,
        first_col,
        last_col,
        tuple(sorted(merges)),
    )


def grouped_header(rows, first_row, protected):
    """Return inferred grouped-header geometry, or ``None`` if it is ambiguous.

    ``rows`` maps absolute row numbers to sparse mappings of absolute column
    numbers. A missing cell is empty; a present ``None`` is occupied but cannot
    be a header label. ``protected`` contains explicit style or number-format
    coordinates, including explicit blanks. Any inferred merge touching one
    of those coordinates rejects that candidate.

    Candidates start at the already-resolved ``first_row`` and span two to
    four consecutive rows. The deepest valid candidate wins. Work is bounded
    to at most four rows and 16,384 columns per candidate, and uses sparse
    anchors rather than scanning every column. Geometry alone cannot tell a
    header from body text, so callers must provide the intended candidate
    rows and treat the result as an inference, not semantic validation.
    """
    if (
        not isinstance(rows, Mapping)
        or type(first_row) is not int
        or first_row not in (1, 2)
        or not isinstance(protected, Set)
    ):
        return None

    for depth in range(_MAX_DEPTH, 1, -1):
        anchors = _candidate_anchors(rows, first_row, depth)
        if anchors is None:
            continue
        result = _build_candidate(anchors, first_row, depth, protected)
        if result is not None:
            return result
    return None
