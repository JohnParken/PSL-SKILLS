# SPDX-License-Identifier: MIT
"""Recover bounded cell projections from a safely parsed worksheet tree."""

from xml.etree import ElementTree as ET

from stdlib_xlsx_input import MAX_CELLS, _col_letters, address


MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
NS = "{" + MAIN + "}"
_CELL_TYPES = {"n", "b", "e", "s", "str", "inlineStr", "d"}


def _in_rectangle(row, column, rectangle):
    """Return whether a 1-based coordinate is inside the requested rectangle."""
    row_start, col_start, row_end, col_end = rectangle
    return row_start <= row <= row_end and col_start <= column <= col_end


def _cell_address(row, column):
    return _col_letters(column) + str(row)


def _add_warning(warnings, code, count=1):
    warnings[code] = warnings.get(code, 0) + count


def _add_gap(gaps, ref, reason, rectangle):
    row, column = address(ref)
    if not _in_rectangle(row, column, rectangle):
        return
    if ref in gaps and reason not in gaps[ref].split("; "):
        gaps[ref] += "; " + reason
    else:
        gaps[ref] = reason


def _has_payload(cell):
    return any(cell.find(NS + local) is not None for local in ("f", "v", "is"))


def _is_format_blank(cell):
    kind = cell.get("t", "n")
    return not _has_payload(cell) and kind == "n"


def _parse_cell(cell, strings):
    """Return the parser-compatible cell dictionary or a local error pair."""
    from stdlib_xlsx import numeric

    formula = cell.find(NS + "f")
    value_node = cell.find(NS + "v")
    kind = cell.get("t", "n")
    text_value = value_node.text if value_node is not None else None
    value = None
    if (kind in ("s", "b") and formula is None
            and (value_node is None or text_value is None)):
        error_code = "missing_shared_string_index" if kind == "s" else "missing_boolean_value"
        reason = "Missing shared string index" if kind == "s" else "Missing boolean value"
        return None, error_code, reason
    if kind == "inlineStr":
        value = "".join(part.text or "" for part in cell.findall(NS + "is/" + NS + "t"))
        if not value:
            value = "".join(part.text or "" for part in cell.findall(NS + "is/" + NS + "r/" + NS + "t"))
    elif kind == "str" and value_node is not None:
        value = text_value or ""
    elif text_value is not None:
        if kind == "s":
            try:
                index = int(text_value)
            except ValueError:
                return None, "invalid_shared_string_index", "Invalid shared string index"
            if not 0 <= index < len(strings) or strings[index] is None:
                return None, "invalid_shared_string_index", "Invalid shared string index"
            value = strings[index]
        elif kind == "b":
            if text_value not in ("0", "1"):
                return None, "invalid_boolean_value", "Invalid boolean value"
            value = text_value == "1"
        elif kind in ("str", "e", "d"):
            value = text_value
        elif kind == "n":
            try:
                value = numeric(text_value)
            except (ValueError, ArithmeticError):
                return None, "invalid_numeric_value", "Invalid numeric value"
        else:
            return None, "unknown_cell_type", "Unknown cell type"
    elif kind not in _CELL_TYPES and not (formula is not None and value_node is None):
        return None, "unknown_cell_type", "Unknown cell type"

    entry = {
        "value": value,
        "type": kind,
        "style": cell.get("s", "0"),
        "formula": formula.text or "" if formula is not None else None,
        "formula_attributes": dict(formula.attrib) if formula is not None else {},
        "cache_status": "unverified" if formula is not None and value_node is not None
        and (text_value is not None or kind == "str") else
        "missing" if formula is not None else "not_applicable",
    }
    return entry, None, None


def _row_number(row_node):
    raw_value = row_node.get("r")
    if raw_value is None:
        return None, None
    try:
        number = int(raw_value)
    except ValueError:
        return None, "invalid_row_index"
    if not 1 <= number <= 1048576:
        return None, "invalid_row_index"
    return number, None


def _recover_missing_coordinates(records, row_number, row_number_error, warnings):
    """Infer only missing coordinates uniquely bracketed by explicit references."""
    valid_refs = [record for record in records if record["coordinate"] is not None]
    inferred_row = row_number
    if inferred_row is None and not row_number_error and valid_refs:
        referenced_rows = {record["coordinate"][0] for record in valid_refs}
        if len(referenced_rows) == 1:
            inferred_row = next(iter(referenced_rows))
    if row_number_error or inferred_row is None:
        return
    if any(record["coordinate"] is not None
           and record["coordinate"][0] != inferred_row for record in records):
        return
    if any(record["invalid_ref"] for record in records):
        return
    if any(record["coordinate"] is not None and record["row_conflict"] for record in records):
        return

    anchors = [index for index, record in enumerate(records)
               if record["coordinate"] is not None]
    for left_index, right_index in zip(anchors, anchors[1:]):
        missing = records[left_index + 1:right_index]
        if not missing:
            continue
        left_row, left_column = records[left_index]["coordinate"]
        right_row, right_column = records[right_index]["coordinate"]
        if left_row != right_row or right_column <= left_column:
            continue
        if right_column - left_column != len(missing) + 1:
            continue
        for offset, record in enumerate(missing, 1):
            record["coordinate"] = (inferred_row, left_column + offset)
            record["inferred"] = True
            if not _is_format_blank(record["cell"]):
                _add_warning(warnings, "recovered_cell_coordinate")


def recover_cells(root, strings, rectangle):
    """Recover parser-shaped cells within a 1-based inclusive rectangle.

    ``root`` must be the safely parsed OOXML worksheet root. Ambiguous or
    malformed cells are reported in ``gaps`` without selecting a value.
    """
    if not isinstance(root, ET.Element):
        raise TypeError("root must be an ElementTree worksheet element")
    if not isinstance(strings, list) or any(value is not None and not isinstance(value, str)
                                            for value in strings):
        raise TypeError("strings must be a list of strings or None")
    if (not isinstance(rectangle, tuple) or len(rectangle) != 4
            or any(isinstance(value, bool) or not isinstance(value, int) for value in rectangle)):
        raise ValueError("rectangle must contain four 1-based integer bounds")
    row_start, col_start, row_end, col_end = rectangle
    if (row_start < 1 or col_start < 1 or row_end < row_start or col_end < col_start
            or row_end > 1048576 or col_end > 16384):
        raise ValueError("rectangle is outside XLSX bounds")

    cells = {}
    gaps = {}
    warnings = {}
    sheet_data = root.find(NS + "sheetData")
    if sheet_data is None:
        return cells, gaps, warnings

    candidates = {}
    conflicted_refs = set()
    unresolved_coordinates = False
    for row_node in sheet_data.findall(NS + "row"):
        row_number, row_number_error = _row_number(row_node)
        if row_number_error:
            _add_warning(warnings, row_number_error)
        records = []
        for cell in row_node.findall(NS + "c"):
            record = {"cell": cell, "coordinate": None, "row_conflict": False,
                      "invalid_ref": False, "inferred": False}
            raw_ref = cell.get("r")
            if raw_ref is not None:
                try:
                    cell_row, cell_column = address(raw_ref)
                except ValueError:
                    record["invalid_ref"] = True
                    _add_warning(warnings, "invalid_cell_reference")
                else:
                    record["coordinate"] = (cell_row, cell_column)
                    if row_number is not None and cell_row != row_number:
                        record["row_conflict"] = True
                        row_ref = _cell_address(row_number, cell_column)
                        cell_ref = _cell_address(cell_row, cell_column)
                        reason = "Row index conflicts with cell address"
                        _add_gap(gaps, row_ref, reason, rectangle)
                        _add_gap(gaps, cell_ref, reason, rectangle)
                        _add_warning(warnings, "row_cell_address_conflict")
            records.append(record)

        _recover_missing_coordinates(records, row_number, row_number_error, warnings)
        for record in records:
            if record["coordinate"] is None:
                if not _is_format_blank(record["cell"]):
                    _add_warning(warnings, "ambiguous_cell_coordinate")
                    unresolved_coordinates = True
                continue
            cell_row, cell_column = record["coordinate"]
            if record["row_conflict"]:
                continue
            if not _in_rectangle(cell_row, cell_column, rectangle):
                continue
            ref = _cell_address(cell_row, cell_column)
            if row_number_error:
                _add_gap(gaps, ref, "Invalid row index", rectangle)
                continue
            entry, error_code, reason = _parse_cell(record["cell"], strings)
            if error_code:
                _add_warning(warnings, error_code)
                _add_gap(gaps, ref, reason, rectangle)
                continue
            if ref in conflicted_refs:
                continue
            if ref not in candidates:
                candidates[ref] = entry
            elif candidates[ref] == entry:
                _add_warning(warnings, "equivalent_duplicate_cell")
            else:
                candidates.pop(ref)
                conflicted_refs.add(ref)
                _add_warning(warnings, "conflicting_duplicate_cell")
                _add_gap(gaps, ref, "Conflicting duplicate cell values", rectangle)

    if unresolved_coordinates:
        raise ValueError("Cannot safely locate a worksheet cell without a unique address")

    for ref, entry in candidates.items():
        if ref not in gaps:
            cells[ref] = entry

    occupied_positions = sum(
        entry["value"] is not None or entry["formula"] is not None
        for entry in cells.values()
    )
    if occupied_positions > MAX_CELLS:
        raise ValueError("Requested range exceeds the supported cell limit")
    return cells, gaps, warnings
