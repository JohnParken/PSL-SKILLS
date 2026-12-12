# SPDX-License-Identifier: MIT
"""Spreadsheet input validation and bounded JSON/CSV parsing."""

import csv
import io
import json
import re
from decimal import Decimal


MAX_CELLS = 200000


MAX_CSV_BYTES = 16 * 1024 * 1024


MAX_CSV_FIELD = 131072


def address(ref):
    if not isinstance(ref, str):
        raise ValueError("Cell addresses must be strings")
    match = re.fullmatch(r"([A-Za-z]{1,3})([1-9][0-9]{0,6})", ref)
    if not match:
        raise ValueError("Invalid cell address: " + ref)
    col = 0
    for char in match[1].upper():
        col = col * 26 + ord(char) - 64
    row = int(match[2])
    if col > 16384 or row > 1048576:
        raise ValueError("Cell address outside XLSX bounds: " + ref)
    return row, col


def clean_text(value):
    if len(value) > 32767 or any(
        ord(c) < 32 and c not in "\t\r\n" or 0xD800 <= ord(c) <= 0xDFFF
        or ord(c) in (0xFFFE, 0xFFFF) for c in value
    ):
        raise ValueError("Invalid XML text or Excel cell text length")
    return value


def _col_letters(col_index):
    name = ""
    value = col_index
    while value > 0:
        value, rem = divmod(value - 1, 26)
        name = chr(65 + rem) + name
    return name


def _expand_sheet_rows(sheet):
    """Expand optional sheet['rows'] + 'start_cell' into standard cell dictionary entries."""
    rows = sheet.get("rows")
    if rows is None:
        return dict(sheet["cells"])
    if not isinstance(rows, list):
        raise ValueError("rows must be a list of row lists")
    start_ref = sheet.get("start_cell", "A1")
    start_row, start_col = address(start_ref)
    expanded = dict(sheet.get("cells") or {})
    for r_off, row_vals in enumerate(rows):
        if not isinstance(row_vals, list):
            raise ValueError("Each entry in rows must be a list")
        for c_off, item in enumerate(row_vals):
            col_num = start_col + c_off
            if col_num > 16384 or start_row + r_off > 1048576:
                raise ValueError("Row expansion exceeds Excel sheet bounds")
            ref = _col_letters(col_num) + str(start_row + r_off)
            if ref in expanded or ref.lower() in {k.lower() for k in expanded}:
                raise ValueError("Duplicate cell address from rows and cells: " + ref)
            if isinstance(item, str) and item.startswith("="):
                raise ValueError(f"Ambiguous formula-like string at {sheet['name']}!{ref}; "
                                 'use {"formula": "..."} for a formula or {"value": "..."} for literal text')
            expanded[ref] = item if isinstance(item, dict) else {"value": item}
    return expanded


def validate_spec(spec, *, allow_charts=False, max_cells=MAX_CELLS):
    if not isinstance(spec, dict) or set(spec) != {"sheets"} or not isinstance(spec["sheets"], list) or not spec["sheets"]:
        raise ValueError('Expected {"sheets": [{"name": "Sheet1", "cells": {...}}]}')
    seen = set()
    total = 0
    from tl_ooxml_charts import MAX_POINTS
    remaining_chart_points = MAX_POINTS
    allowed_sheet_keys = {"name", "cells", "rows", "start_cell", "charts"} if allow_charts else {"name", "cells", "rows", "start_cell"}
    normalized = []
    supported_sheet_fields = ", ".join(sorted(allowed_sheet_keys))
    for sheet_index, sheet in enumerate(spec["sheets"]):
        if not isinstance(sheet, dict):
            raise ValueError(
                "Invalid sheets[] object; supported fields: " + supported_sheet_fields
                + "; invalid object at sheets[" + str(sheet_index) + "]"
            )
        unknown_fields = set(sheet) - allowed_sheet_keys
        if unknown_fields:
            field_paths = ", ".join(
                "sheets[" + str(sheet_index) + "]." + str(field)
                for field in sorted(unknown_fields, key=str)
            )
            if "charts" in unknown_fields and not allow_charts:
                raise ValueError(
                    "charts specification is only supported in create; invalid field at "
                    + field_paths + "; supported fields: " + supported_sheet_fields
                )
            if sheet.keys() & {"merges", "orientation"}:
                raise ValueError(
                    "merges/orientation are not supported inside sheets[]. "
                    "Provide cells for the automatic report layout in create; invalid field at "
                    + field_paths + "; supported fields: " + supported_sheet_fields
                )
            raise ValueError(
                "Invalid sheets[] object; supported fields: " + supported_sheet_fields
                + "; unknown field path: " + field_paths
            )
        if "name" not in sheet or ("cells" not in sheet and "rows" not in sheet):
            raise ValueError("Each sheet requires name and cells or rows at sheets[" + str(sheet_index) + "]")
        name = sheet["name"]
        if not isinstance(name, str) or not 1 <= len(name) <= 31 or re.search(r"[\\/?*\[\]:]", name) or name.startswith("'") or name.endswith("'"):
            raise ValueError("Invalid sheet name at sheets[" + str(sheet_index) + "].name")
        clean_text(name)
        if name.casefold() in seen:
            raise ValueError("Duplicate sheet name")
        seen.add(name.casefold())
        if "cells" in sheet and not isinstance(sheet["cells"], dict):
            raise ValueError("cells must be an object at sheets[" + str(sheet_index) + "].cells")
        merged_cells = _expand_sheet_rows(sheet)
        if sheet.get("charts") is not None:
            from tl_openpyxl_write import validate_chart_specs
            remaining_chart_points = validate_chart_specs(sheet["charts"], remaining_chart_points)
        refs = set()
        for ref, entry in merged_cells.items():
            address(ref)
            if ref.upper() in refs:
                raise ValueError("Duplicate cell address")
            refs.add(ref.upper())
            if (not isinstance(entry, dict)
                    or set(entry) - {"value", "formula", "style", "number_format"}
                    or ("value" in entry) == ("formula" in entry)):
                raise ValueError("Each cell needs exactly one of value/formula and optional style/number_format")
            if "number_format" in entry:
                fmt = entry["number_format"]
                if not isinstance(fmt, str) or not 1 <= len(fmt) <= 120:
                    raise ValueError("number_format must be a 1..120 character format string")
                clean_text(fmt)
            total += 1
            if total > max_cells:
                raise ValueError("Too many cells")
        sheet_copy = dict(sheet)
        sheet_copy.pop("rows", None)
        sheet_copy.pop("start_cell", None)
        sheet_copy["cells"] = merged_cells
        normalized.append(sheet_copy)
    return normalized


MAX_JSON_DEPTH = 128


def check_json_depth(text):
    """Bound structural nesting independently of CPython decoder recursion."""
    depth = 0
    quoted = False
    escaped = False
    for character in text:
        if quoted:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == '"':
                quoted = False
        elif character == '"':
            quoted = True
        elif character in "[{":
            depth += 1
            if depth > MAX_JSON_DEPTH:
                raise ValueError("JSON nesting exceeds supported depth: " + str(MAX_JSON_DEPTH))
        elif character in "}]":
            depth -= 1


def parse_spec(text):
    """Read a strict JSON specification from already bounded text."""
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("Duplicate JSON key: " + key)
            result[key] = value
        return result
    def reject(value):
        raise ValueError("Invalid JSON number: " + value)
    try:
        check_json_depth(text)
        return json.loads(text, parse_float=Decimal,
                          parse_constant=reject, object_pairs_hook=pairs)
    except RecursionError as exc:
        raise ValueError("JSON nesting exceeds supported parser depth") from exc


def read_spec(path, max_bytes=None):
    if max_bytes is None:
        with open(path, encoding="utf-8-sig") as handle:
            return parse_spec(handle.read())
    if type(max_bytes) is not int or max_bytes < 1:
        raise ValueError("JSON byte limit must be a positive integer")
    with open(path, "rb") as handle:
        data = handle.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError("JSON query exceeds byte limit: " + str(max_bytes))
    return parse_spec(data.decode("utf-8-sig"))
